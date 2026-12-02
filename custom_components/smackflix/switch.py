"""Each PC's auto sleep: the PC sleeps a while after VLC closes."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SmackflixConfigEntry
from .entity import SmackflixEntity, add_for_each_device
from .hub import Device, SmackflixHub


async def async_setup_entry(hass: HomeAssistant, entry: SmackflixConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    add_for_each_device(
        hass,
        hub,
        entry.entry_id,
        lambda device: [] if device.downloader else [AutoSleepSwitch(hub, device)],
        async_add_entities,
        entry.async_on_unload,
    )


class AutoSleepSwitch(SmackflixEntity, SwitchEntity):
    _attr_translation_key = "auto_sleep"
    _attr_icon = "mdi:power-sleep"

    def __init__(self, hub: SmackflixHub, device: Device) -> None:
        super().__init__(hub, device)
        self._attr_unique_id = f"{device.agent_id}_auto_sleep"

    @property
    def is_on(self) -> bool | None:
        value = self.device.remote_state.get("auto_sleep_enabled")
        return value if isinstance(value, bool) else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.hub.command(self.device.agent_id, "set_auto_sleep", {"enabled": True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.hub.command(self.device.agent_id, "set_auto_sleep", {"enabled": False})
