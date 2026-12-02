"""
Smackflix's Firebase Realtime Database over its REST API: the Assistant talks
to the PCs the way the phone does, writing commands into each PC's command
slot and following what the PCs publish. Nothing here goes through the
Smackflix Downloader.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import aiohttp

from .const import FIREBASE_DATABASE_URL, FIREBASE_WEB_API_KEY, GOOGLE_DEVICE_CLIENT_ID, GOOGLE_DEVICE_CLIENT_SECRET

_LOGGER = logging.getLogger(__name__)

# An ID token lasts an hour; streams reopen with a new one before that.
TOKEN_MARGIN_SECONDS = 300
RETRY_SECONDS = 5


class SmackflixAuthError(Exception):
    """The sign-in is no longer valid."""


class FirebaseClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        refresh_token: str,
        uid: str,
        on_refresh_token: Callable[[str], None] | None = None,
    ) -> None:
        self._session = session
        self._refresh_token = refresh_token
        self.uid = uid
        self._on_refresh_token = on_refresh_token
        self._id_token: str | None = None
        self._valid_until = 0.0
        self._token_lock = asyncio.Lock()

    async def id_token(self) -> str:
        async with self._token_lock:
            if self._id_token and time.monotonic() < self._valid_until:
                return self._id_token
            async with self._session.post(
                f"https://securetoken.googleapis.com/v1/token?key={FIREBASE_WEB_API_KEY}",
                data={"grant_type": "refresh_token", "refresh_token": self._refresh_token},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as response:
                payload = await response.json(content_type=None)
                if response.status in (400, 401, 403):
                    raise SmackflixAuthError(str(payload.get("error", {}).get("message", "Sign-in expired")))
                response.raise_for_status()
            self._id_token = str(payload["id_token"])
            self._valid_until = time.monotonic() + max(60.0, float(payload.get("expires_in", 3600)) - TOKEN_MARGIN_SECONDS)
            new_refresh = str(payload.get("refresh_token") or self._refresh_token)
            if new_refresh != self._refresh_token:
                self._refresh_token = new_refresh
                if self._on_refresh_token is not None:
                    self._on_refresh_token(new_refresh)
            return self._id_token

    def _url(self, path: str) -> str:
        return f"{FIREBASE_DATABASE_URL}/users/{self.uid}/{path}.json"

    async def get(self, path: str, *, shallow: bool = False) -> Any:
        params = {"auth": await self.id_token()}
        if shallow:
            params["shallow"] = "true"
        async with self._session.get(self._url(path), params=params, timeout=aiohttp.ClientTimeout(total=30)) as response:
            response.raise_for_status()
            return await response.json(content_type=None)

    async def put(self, path: str, value: Any) -> None:
        async with self._session.put(
            self._url(path),
            params={"auth": await self.id_token(), "print": "silent"},
            json=value,
            timeout=aiohttp.ClientTimeout(total=20),
        ) as response:
            response.raise_for_status()

    async def delete(self, path: str) -> None:
        async with self._session.delete(
            self._url(path),
            params={"auth": await self.id_token(), "print": "silent"},
            timeout=aiohttp.ClientTimeout(total=20),
        ) as response:
            response.raise_for_status()

    async def send_command(self, agent_id: str, command: str, extra: dict[str, Any] | None = None) -> str:
        """
        Writes a command into a PC's slot, as the phone does, and returns its
        id; a PC skips commands older than 30 s.
        """
        command_id = f"cmd_{time.time_ns() // 1000}"
        await self.put(
            f"agents/{agent_id}/remote_command",
            {
                **(extra or {}),
                "id": command_id,
                "command": command,
                "sent_at": {".sv": "timestamp"},
            },
        )
        return command_id

    async def stream(
        self,
        path: str,
        on_value: Callable[[Any, bool], Awaitable[None] | None],
        stop: asyncio.Event,
    ) -> None:
        """
        Follows [path]: calls on_value(value, first) with its whole value each
        time it changes, first=True for what is there when the stream opens.
        Reconnects until [stop] is set.
        """
        while not stop.is_set():
            try:
                token = await self.id_token()
                opened = time.monotonic()
                lifetime = max(60.0, self._valid_until - time.monotonic())
                async with self._session.get(
                    self._url(path),
                    params={"auth": token},
                    headers={"Accept": "text/event-stream"},
                    timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=90),
                ) as response:
                    response.raise_for_status()
                    value: Any = None
                    first = True
                    event_name = None
                    async for raw in response.content:
                        if stop.is_set() or time.monotonic() - opened > lifetime:
                            break
                        line = raw.decode("utf-8").rstrip("\r\n")
                        if line.startswith("event:"):
                            event_name = line.split(":", 1)[1].strip()
                            continue
                        if not line.startswith("data:"):
                            continue
                        data = line.split(":", 1)[1].strip()
                        if event_name in ("auth_revoked", "cancel"):
                            break
                        if event_name not in ("put", "patch"):
                            continue
                        try:
                            event = json.loads(data)
                        except ValueError:
                            continue
                        value = apply_event(value, event_name, event.get("path", "/"), event.get("data"))
                        result = on_value(value, first)
                        if asyncio.iscoroutine(result):
                            await result
                        first = False
            except SmackflixAuthError:
                raise
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - keep following through network trouble
                _LOGGER.debug("Stream of %s closed: %r", path, exc)
                try:
                    await asyncio.wait_for(stop.wait(), RETRY_SECONDS)
                except asyncio.TimeoutError:
                    pass


def apply_event(value: Any, event_name: str, path: str, data: Any) -> Any:
    """Applies a database stream event to the copy in value and returns the new value."""
    parts = [part for part in str(path).split("/") if part]
    if event_name == "patch":
        for key, child in (data if isinstance(data, dict) else {}).items():
            value = apply_event(value, "put", "/".join([*parts, str(key)]), child)
        return value
    if not parts:
        return data
    root = value if isinstance(value, dict) else {}
    node = root
    for part in parts[:-1]:
        child = node.get(part)
        if not isinstance(child, dict):
            child = node[part] = {}
        node = child
    if data is None:
        node.pop(parts[-1], None)
    else:
        node[parts[-1]] = data
    return root


async def start_device_sign_in(session: aiohttp.ClientSession) -> dict[str, Any]:
    """Google's device sign-in: a code for the user to enter at google.com/device."""
    if not GOOGLE_DEVICE_CLIENT_ID:
        raise SmackflixAuthError("Device sign-in is not set up in this version")
    async with session.post(
        "https://oauth2.googleapis.com/device/code",
        data={"client_id": GOOGLE_DEVICE_CLIENT_ID, "scope": "openid email profile"},
        timeout=aiohttp.ClientTimeout(total=20),
    ) as response:
        payload = await response.json(content_type=None)
        if response.status != 200:
            raise SmackflixAuthError(str(payload.get("error_description") or payload.get("error") or "Google refused"))
    return payload


async def finish_device_sign_in(session: aiohttp.ClientSession, device_code: str) -> dict[str, str] | None:
    """The Firebase sign-in once the code was entered, None while it was not."""
    async with session.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": GOOGLE_DEVICE_CLIENT_ID,
            "client_secret": GOOGLE_DEVICE_CLIENT_SECRET,
            "device_code": device_code,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        },
        timeout=aiohttp.ClientTimeout(total=20),
    ) as response:
        payload = await response.json(content_type=None)
        if response.status != 200:
            if payload.get("error") in ("authorization_pending", "slow_down"):
                return None
            raise SmackflixAuthError(str(payload.get("error_description") or payload.get("error") or "Google refused"))
    async with session.post(
        f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithIdp?key={FIREBASE_WEB_API_KEY}",
        json={
            "postBody": f"id_token={payload['id_token']}&providerId=google.com",
            "requestUri": "http://localhost",
            "returnSecureToken": True,
        },
        timeout=aiohttp.ClientTimeout(total=20),
    ) as response:
        account = await response.json(content_type=None)
        if response.status != 200:
            raise SmackflixAuthError(str(account.get("error", {}).get("message", "Firebase refused the sign-in")))
    return {"refresh_token": account["refreshToken"], "uid": account["localId"], "email": account.get("email", "")}
