"""
One Smackflix account in Home Assistant: its PCs and Downloaders, what each
publishes, and the commands sent to them.

Traffic stays small, since Firebase's free plan is shared by every Smackflix
user: per PC it follows only the playback state, which a PC writes when
something changes, and its events. The library is fetched only while
browsing, and posters one at a time as they show.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.dispatcher import async_dispatcher_send

from .const import CONF_DEFAULT_PC, DOMAIN, EVENT_SMACKFLIX, SIGNAL_EVENT, SIGNAL_NEW_DEVICE, SIGNAL_UPDATE
from .firebase import FirebaseClient, SmackflixAuthError

_LOGGER = logging.getLogger(__name__)

# New PCs and Downloaders are looked for this often.
DISCOVERY_INTERVAL_SECONDS = 30 * 60
LIBRARY_MAX_AGE_SECONDS = 10 * 60
ANSWER_TIMEOUT_SECONDS = 15
# A PC writes its receipt as a command arrives, in about half a second.
RECEIPT_SECONDS = 2
RECEIPT_CHECK_SECONDS = 0.3
VOLUME_STEP = 10

ANY_PC_ON = "any_pc_on"
PC_WITH_VLC = "pc_with_vlc"
PC_IN_USE = "pc_in_use"
# The Send command action: which PCs may take it, the PC's command, its data.
COMMANDS: dict[str, tuple[str, str, dict[str, Any]]] = {
    "smart_button": (ANY_PC_ON, "smart_button", {}),
    "skip_or_next": (ANY_PC_ON, "skip_or_next", {}),
    "play_next": (ANY_PC_ON, "play", {"target": "next"}),
    "play_current": (ANY_PC_ON, "play", {"target": "current"}),
    "play_previous": (ANY_PC_ON, "play", {"target": "prev"}),
    "play_series": (ANY_PC_ON, "curr_episode", {}),
    "play_movie": (ANY_PC_ON, "play_movie", {}),
    "pause": (PC_WITH_VLC, "pause_toggle", {}),
    "resume": (PC_WITH_VLC, "pause_toggle", {}),
    "stop": (PC_WITH_VLC, "close_vlc", {}),
    "skip_intro": (PC_WITH_VLC, "skip_intro", {}),
    "seek_back": (PC_WITH_VLC, "seek_backward", {}),
    "seek_forward": (PC_WITH_VLC, "seek_forward", {}),
    "set_volume": (PC_WITH_VLC, "volume_set", {}),
    "volume_up": (PC_WITH_VLC, "volume_adjust", {"delta": VOLUME_STEP}),
    "volume_down": (PC_WITH_VLC, "volume_adjust", {"delta": -VOLUME_STEP}),
    "mute": (PC_WITH_VLC, "toggle_vlc_mute", {}),
    "next_subtitle_track": (PC_WITH_VLC, "cycle_subtitle_track", {}),
    "next_audio_track": (PC_WITH_VLC, "cycle_audio_track", {}),
    "sleep": (PC_IN_USE, "sleep_pc", {}),
    "shut_down": (PC_IN_USE, "shutdown_pc", {}),
    "auto_sleep_on": (PC_IN_USE, "set_auto_sleep", {"enabled": True}),
    "auto_sleep_off": (PC_IN_USE, "set_auto_sleep", {"enabled": False}),
    "switch_displays": (PC_IN_USE, "toggle_display_profiles", {}),
}


@dataclass
class Device:
    agent_id: str
    name: str
    downloader: bool = False
    remote_state: dict[str, Any] = field(default_factory=dict)
    # The last thing an episode_started event said, for the media title.
    now_playing: dict[str, Any] = field(default_factory=dict)
    catalog: dict[str, Any] | None = None
    catalog_at: float = 0.0
    # Sends a receipt for each command; older PCs do not.
    acks: bool = False


class SmackflixHub:
    def __init__(self, hass: HomeAssistant, entry_id: str, client: FirebaseClient) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self.client = client
        self.devices: dict[str, Device] = {}
        self._stop = asyncio.Event()
        self._tasks: list[asyncio.Task] = []
        self._posters: dict[tuple[str, str], bytes] = {}

    # Lifecycle

    async def async_start(self) -> None:
        await self._discover()
        self._tasks.append(self.hass.async_create_background_task(self._rediscover(), "smackflix-discovery"))

    async def async_stop(self) -> None:
        self._stop.set()
        for task in self._tasks:
            task.cancel()
        self._tasks.clear()

    async def _rediscover(self) -> None:
        while not self._stop.is_set():
            try:
                await asyncio.wait_for(self._stop.wait(), DISCOVERY_INTERVAL_SECONDS)
                return
            except asyncio.TimeoutError:
                pass
            try:
                await self._discover()
            except Exception as exc:  # noqa: BLE001
                _LOGGER.debug("Looking for new Smackflix PCs failed: %r", exc)

    async def _discover(self) -> None:
        # A PC answers the phone's searches in pc_answers; older PCs only
        # have a library.
        answers = await self.client.get("pc_answers") or {}
        libraries = await self.client.get("library_responses", shallow=True) or {}
        pcs = set(answers) | set(libraries)
        downloaders = await self.client.get("downloaders") or {}
        for index, agent_id in enumerate(sorted(pcs)):
            if agent_id not in self.devices:
                self._add(Device(agent_id=agent_id, name=f"PC {index + 1}"))
            answer = answers.get(agent_id)
            self.devices[agent_id].acks = isinstance(answer, dict) and answer.get("acks") is True
        for agent_id, info in sorted(downloaders.items()):
            if agent_id not in self.devices and isinstance(info, dict):
                self._add(Device(agent_id=agent_id, name=str(info.get("name") or "Home server"), downloader=True))

    def _add(self, device: Device) -> None:
        self.devices[device.agent_id] = device
        if not device.downloader:
            self._follow(device, "remote_state", self._on_remote_state)
        self._follow(device, "event", self._on_event)
        async_dispatcher_send(self.hass, SIGNAL_NEW_DEVICE.format(entry_id=self.entry_id), device)

    def _follow(self, device: Device, child: str, handler: Any) -> None:
        async def run() -> None:
            try:
                await self.client.stream(
                    f"agents/{device.agent_id}/{child}",
                    lambda value, first: handler(device, value, first),
                    self._stop,
                )
            except SmackflixAuthError as exc:
                _LOGGER.error("The Smackflix sign-in stopped working: %s", exc)
                self.hass.config_entries.async_get_entry(self.entry_id).async_start_reauth(self.hass)

        self._tasks.append(self.hass.async_create_background_task(run(), f"smackflix-{child}-{device.agent_id}"))

    def _on_remote_state(self, device: Device, value: Any, _first: bool) -> None:
        device.remote_state = dict(value) if isinstance(value, dict) else {}
        async_dispatcher_send(self.hass, SIGNAL_UPDATE.format(entry_id=self.entry_id, agent_id=device.agent_id))

    def _on_event(self, device: Device, value: Any, first: bool) -> None:
        # What waits there when the stream opens happened before.
        if first or not isinstance(value, dict) or not value.get("type"):
            return
        event = {key: item for key, item in value.items() if key != "at"}
        if event["type"] == "episode_started":
            device.now_playing = event
            async_dispatcher_send(self.hass, SIGNAL_UPDATE.format(entry_id=self.entry_id, agent_id=device.agent_id))
        self.hass.bus.async_fire(EVENT_SMACKFLIX, {"device_id": device.agent_id, "device_name": device.name, **event})
        async_dispatcher_send(self.hass, SIGNAL_EVENT.format(entry_id=self.entry_id, agent_id=device.agent_id), event)

    # Commands

    async def command(self, agent_id: str, command: str, extra: dict[str, Any] | None = None) -> None:
        await self.client.send_command(agent_id, command, extra)

    def default_pc(self) -> str | None:
        return self.hass.config_entries.async_get_entry(self.entry_id).options.get(CONF_DEFAULT_PC)

    def pc_name(self, device: Device) -> str:
        """The name the PC has in Home Assistant, which the user may change."""
        entry = dr.async_get(self.hass).async_get_device(identifiers={(DOMAIN, device.agent_id)})
        return (entry and (entry.name_by_user or entry.name)) or device.name

    async def send(
        self,
        key: str,
        agent_id: str | None = None,
        name: str | None = None,
        value: float | None = None,
    ) -> None:
        """
        The Send command action: to the PC asked for, or else the PC playing,
        then the default PC, then for commands that start something any PC
        that answers. Commands for what plays do nothing when nothing plays.
        """
        kind, command, data = COMMANDS[key]
        if key in ("play_series", "play_movie") and not name:
            raise HomeAssistantError("Name the series or movie to play")
        if key == "set_volume" and value is None:
            raise HomeAssistantError("Set volume needs a value from 0 to 100")
        targets = [self.devices[agent_id]] if agent_id else self._targets(kind)
        if key == "pause":
            targets = [device for device in targets if device.remote_state.get("playing")]
        elif key == "resume":
            targets = [device for device in targets if device.remote_state.get("state") == "paused"]
        silent = []
        for device in targets:
            extra = dict(data)
            if key in ("play_series", "play_movie"):
                found = await self._find(device, "tv_shows" if key == "play_series" else "movies", name)
                if found is None:
                    continue
                extra["series_id" if key == "play_series" else "movie_id"] = found
            elif key == "skip_intro":
                extra["intro_id"] = device.remote_state.get("intro_id")
            elif key in ("seek_back", "seek_forward"):
                extra["seconds"] = int(value or 10)
            elif key == "set_volume":
                extra["value"] = round(value)
            if await self._deliver(device, command, extra):
                return
            silent.append(device)
            if device.remote_state.get("connected"):
                # Its VLC looked open, but the PC went to sleep or off without saying so.
                device.remote_state = {**device.remote_state, "connected": False, "playing": False}
                async_dispatcher_send(self.hass, SIGNAL_UPDATE.format(entry_id=self.entry_id, agent_id=device.agent_id))
        if silent:
            raise HomeAssistantError(f"{', '.join(self.pc_name(device) for device in silent)} did not answer")
        if targets:
            raise HomeAssistantError(f"No Smackflix PC has {name}")
        if kind != PC_WITH_VLC:
            raise HomeAssistantError("No Smackflix PC found")

    def _targets(self, kind: str) -> list[Device]:
        """The PCs to try in turn: the ones with VLC open, then the default, then those used last."""
        pcs = sorted(
            (device for device in self.devices.values() if not device.downloader),
            key=lambda device: -int(device.remote_state.get("updated_at_ms") or 0),
        )
        default = self.devices.get(self.default_pc() or "")
        with_vlc = sorted(
            (device for device in pcs if device.remote_state.get("connected")),
            key=lambda device: (not device.remote_state.get("playing"), device is not default),
        )
        if kind == PC_WITH_VLC:
            return with_vlc
        rest: list[Device] = []
        for device in ([default] if default else []) + pcs:
            if device not in with_vlc and device not in rest:
                rest.append(device)
        return with_vlc + (rest if kind == ANY_PC_ON else rest[:1])

    async def _deliver(self, device: Device, command: str, extra: dict[str, Any]) -> bool:
        """Sends the command; True once the PC's receipt shows, False if none came."""
        command_id = await self.client.send_command(device.agent_id, command, {**extra, "ack": True})
        if not device.acks:
            return True
        receipt = f"agents/{device.agent_id}/command_ack"
        deadline = time.monotonic() + RECEIPT_SECONDS
        while time.monotonic() < deadline:
            await asyncio.sleep(RECEIPT_CHECK_SECONDS)
            if await self.client.get(receipt) == command_id:
                return True
        # Taken back, so the PC does not run it when it wakes within the 30 s.
        await self.client.delete(f"agents/{device.agent_id}/remote_command")
        return await self.client.get(receipt) == command_id

    async def _find(self, device: Device, kind: str, name: str) -> str | None:
        """The id of the series or movie called name in this PC's library."""
        library_hash = await self.client.get(f"pc_answers/{device.agent_id}/library_hash")
        await self._load_library(device, library_hash if isinstance(library_hash, str) else None)
        items = [item for item in device.catalog.get(kind) or [] if isinstance(item, dict) and item.get("id")]
        wanted = name.strip().casefold()
        for item in items:
            if str(item.get("name", "")).casefold() == wanted:
                return str(item["id"])
        for item in items:
            if wanted in str(item.get("name", "")).casefold():
                return str(item["id"])
        return None

    async def library(self, agent_id: str) -> dict[str, Any]:
        """The PC's library, asked for afresh at most every few minutes."""
        device = self.devices[agent_id]
        if device.catalog is not None and time.monotonic() - device.catalog_at < LIBRARY_MAX_AGE_SECONDS:
            return device.catalog
        request_id = f"ha_{time.time_ns() // 1000}"
        await self.command(agent_id, "refresh_library", {"request_id": request_id})
        deadline = time.monotonic() + ANSWER_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            await asyncio.sleep(1)
            # The small answer, so waiting downloads a few bytes. A PC
            # uploads its library only when it changed, then names the new
            # hash in its answer.
            answer = await self.client.get(f"pc_answers/{agent_id}")
            if not isinstance(answer, dict) or answer.get("request_id") != request_id:
                continue
            library_hash = answer.get("library_hash")
            if library_hash and await self.client.get(f"library_responses/{agent_id}/hash") == library_hash:
                await self._load_library(device, library_hash)
                device.catalog_at = time.monotonic()
                return device.catalog
        if device.catalog is not None:
            return device.catalog
        # Asleep or closed: what it uploaded last time.
        await self._load_library(device, None)
        return device.catalog

    async def _load_library(self, device: Device, library_hash: str | None) -> None:
        if device.catalog is not None and (not library_hash or device.catalog.get("hash") == library_hash):
            return
        catalog = await self.client.get(f"library_responses/{device.agent_id}") or {}
        device.catalog = catalog if isinstance(catalog, dict) else {}

    async def poster(self, agent_id: str, key: str) -> bytes | None:
        cached = self._posters.get((agent_id, key))
        if cached is not None:
            return cached
        value = await self.client.get(f"posters/{key}")
        if not isinstance(value, str):
            # PCs on older code keep their own.
            value = await self.client.get(f"agents/{agent_id}/posters/{key}")
        if not isinstance(value, str):
            return None
        image = base64.b64decode(value)
        self._posters[(agent_id, key)] = image
        return image
