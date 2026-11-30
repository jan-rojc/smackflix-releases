"""Each PC's Go next: skips the intro while it plays, otherwise starts the next episode; for remotes and automations."""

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
        lambda device: [] if device.downloader else [GoNextButton(hub, device)],
        async_add_entities,
        entry.async_on_unload,
    )


class GoNextButton(SmackflixEntity, ButtonEntity):
    _attr_translation_key = "go_next"
    _attr_icon = "mdi:skip-next"

    def __init__(self, hub: SmackflixHub, device: Device) -> None:
        super().__init__(hub, device)
        self._attr_unique_id = f"{device.agent_id}_go_next"

    async def async_press(self) -> None:
        await self.hub.send("go_next", self.device.agent_id)
