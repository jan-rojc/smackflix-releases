"""
Each PC's buttons, for remotes and dashboards: Smart button skips the intro
while it plays, plays the next episode near the end and otherwise pauses or
resumes; Skip or next skips the intro, otherwise starts the next episode;
Sleep puts the PC to sleep.
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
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
        lambda device: [] if device.downloader else [SmartButton(hub, device), SkipOrNextButton(hub, device), SleepButton(hub, device)],
        async_add_entities,
        entry.async_on_unload,
    )


class SkipOrNextButton(SmackflixEntity, ButtonEntity):
    _attr_translation_key = "skip_or_next"
    _attr_icon = "mdi:skip-next"

    def __init__(self, hub: SmackflixHub, device: Device) -> None:
        super().__init__(hub, device)
        self._attr_unique_id = f"{device.agent_id}_skip_or_next"

    async def async_press(self) -> None:
        await self.hub.send("skip_or_next", self.device.agent_id)


class SmartButton(SmackflixEntity, ButtonEntity):
    _attr_translation_key = "smart_button"
    _attr_icon = "mdi:play-pause"

    def __init__(self, hub: SmackflixHub, device: Device) -> None:
        super().__init__(hub, device)
        self._attr_unique_id = f"{device.agent_id}_smart_button"

    async def async_press(self) -> None:
        await self.hub.send("smart_button", self.device.agent_id)


class SleepButton(SmackflixEntity, ButtonEntity):
    _attr_translation_key = "sleep"
    _attr_icon = "mdi:power-sleep"

    def __init__(self, hub: SmackflixHub, device: Device) -> None:
        super().__init__(hub, device)
        self._attr_unique_id = f"{device.agent_id}_sleep"

    async def async_press(self) -> None:
        await self.hub.send("sleep", self.device.agent_id)
