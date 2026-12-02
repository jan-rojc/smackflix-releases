"""
Setting up the Smackflix Assistant: with Google's device sign-in (a code to
enter at google.com/device), or with one click when the Smackflix Downloader
app already signed in and handed its session to Home Assistant. Configure
picks the default PC when there are several.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.hassio import HassioServiceInfo

from .const import CONF_DEFAULT_PC, CONF_EMAIL, CONF_REFRESH_TOKEN, CONF_UID, DOMAIN
from .firebase import SmackflixAuthError, finish_device_sign_in, start_device_sign_in


class SmackflixConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._device_code: dict[str, Any] | None = None
        self._discovered: dict[str, Any] | None = None

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SmackflixOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self.async_step_device_code()

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_device_code()

    async def async_step_device_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Shows the code; Submit checks whether it was entered."""
        session = async_get_clientsession(self.hass)
        errors: dict[str, str] = {}
        if user_input is not None and self._device_code is not None:
            try:
                account = await finish_device_sign_in(session, self._device_code["device_code"])
            except SmackflixAuthError:
                # Declined or expired: a new code follows.
                self._device_code = None
                errors["base"] = "sign_in_failed"
            else:
                if account is None:
                    errors["base"] = "not_entered"
                else:
                    return await self._finish(account)
        if self._device_code is None:
            try:
                self._device_code = await start_device_sign_in(session)
            except SmackflixAuthError:
                return self.async_abort(reason="device_sign_in_unavailable")
            except Exception:  # noqa: BLE001
                return self.async_abort(reason="cannot_connect")
        return self.async_show_form(
            step_id="device_code",
            errors=errors,
            description_placeholders={
                "url": self._device_code.get("verification_url") or "https://www.google.com/device",
                "code": self._device_code["user_code"],
            },
        )

    async def async_step_hassio(self, discovery_info: HassioServiceInfo) -> ConfigFlowResult:
        """The Smackflix Downloader app signed in and handed over its session."""
        config = discovery_info.config
        if not config.get("refresh_token") or not config.get("uid"):
            return self.async_abort(reason="invalid_discovery")
        await self.async_set_unique_id(str(config["uid"]))
        self._abort_if_unique_id_configured()
        self._discovered = dict(config)
        return await self.async_step_hassio_confirm()

    async def async_step_hassio_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._discovered is not None
        if user_input is not None:
            return await self._finish({
                "refresh_token": self._discovered["refresh_token"],
                "uid": self._discovered["uid"],
                "email": self._discovered.get("email", ""),
            })
        return self.async_show_form(
            step_id="hassio_confirm",
            description_placeholders={"email": self._discovered.get("email") or "your Google account"},
        )

    async def _finish(self, account: dict[str, str]) -> ConfigFlowResult:
        data = {
            CONF_REFRESH_TOKEN: account["refresh_token"],
            CONF_UID: account["uid"],
            CONF_EMAIL: account.get("email", ""),
        }
        await self.async_set_unique_id(account["uid"])
        if self.source == "reauth":
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data=data)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=account.get("email") or "Smackflix", data=data)


class SmackflixOptionsFlow(OptionsFlow):
    """The default PC: where commands go when no PC is playing."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        hub = self.config_entry.runtime_data
        pcs = {device.agent_id: hub.pc_name(device) for device in hub.devices.values() if not device.downloader}
        if len(pcs) < 2:
            return self.async_abort(reason="one_pc")
        default = self.config_entry.options.get(CONF_DEFAULT_PC)
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {vol.Required(CONF_DEFAULT_PC, default=default if default in pcs else next(iter(pcs))): vol.In(pcs)}
            ),
        )
