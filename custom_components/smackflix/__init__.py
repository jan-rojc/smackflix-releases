"""Smackflix Assistant: Smackflix's PCs as media players in Home Assistant, with events and a Send command action for automations."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .const import CONF_REFRESH_TOKEN, CONF_UID, DOMAIN
from .firebase import FirebaseClient, SmackflixAuthError
from .hub import COMMANDS, SmackflixHub

PLATFORMS = [Platform.MEDIA_PLAYER, Platform.SWITCH, Platform.BUTTON, Platform.EVENT]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

SEND_COMMAND_SCHEMA = vol.Schema(
    {
        vol.Required("command"): vol.In(list(COMMANDS)),
        vol.Optional("pc"): cv.string,
        vol.Optional("name"): cv.string,
        vol.Optional("value"): vol.Coerce(float),
    }
)

type SmackflixConfigEntry = ConfigEntry[SmackflixHub]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def send_command(call: ServiceCall) -> None:
        hub, agent_id = _hub_for(hass, call.data.get("pc"))
        await hub.send(call.data["command"], agent_id, call.data.get("name"), call.data.get("value"))

    hass.services.async_register(DOMAIN, "send_command", send_command, schema=SEND_COMMAND_SCHEMA)
    return True


def _hub_for(hass: HomeAssistant, device_id: str | None) -> tuple[SmackflixHub, str | None]:
    """The account to send through, and the PC when the action names one."""
    hubs = {
        entry.entry_id: entry.runtime_data
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    }
    if device_id:
        device = dr.async_get(hass).async_get(device_id)
        for entry_id in device.config_entries if device else ():
            for domain, agent_id in device.identifiers:
                if domain == DOMAIN and entry_id in hubs and agent_id in hubs[entry_id].devices:
                    return hubs[entry_id], agent_id
        raise HomeAssistantError("That device is not a Smackflix PC")
    if not hubs:
        raise HomeAssistantError("The Smackflix Assistant is not set up")
    if len(hubs) > 1:
        raise HomeAssistantError("More than one Smackflix account is set up, so pick a PC")
    return next(iter(hubs.values())), None


async def async_setup_entry(hass: HomeAssistant, entry: SmackflixConfigEntry) -> bool:
    def save_refresh_token(token: str) -> None:
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_REFRESH_TOKEN: token})

    client = FirebaseClient(
        async_get_clientsession(hass),
        entry.data[CONF_REFRESH_TOKEN],
        entry.data[CONF_UID],
        on_refresh_token=save_refresh_token,
    )
    hub = SmackflixHub(hass, entry.entry_id, client)
    try:
        await client.id_token()
        await hub.async_start()
    except SmackflixAuthError as exc:
        await hub.async_stop()
        raise ConfigEntryAuthFailed(str(exc)) from exc
    except Exception as exc:
        await hub.async_stop()
        raise ConfigEntryNotReady(f"Could not reach Smackflix: {exc}") from exc
    entry.runtime_data = hub
    # Each platform adds the devices found so far, then those found later.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SmackflixConfigEntry) -> bool:
    await entry.runtime_data.async_stop()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
