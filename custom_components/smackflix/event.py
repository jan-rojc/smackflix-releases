"""
Smackflix events as event entities, for automations: an episode or movie
started or was watched to the end, a PC is about to sleep, a download
finished. Each also goes on the event bus as smackflix_event.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import SmackflixConfigEntry
from .const import DOWNLOADER_EVENT_TYPES, PC_EVENT_TYPES, SIGNAL_EVENT
from .entity import SmackflixEntity, add_for_each_device
from .hub import Device, SmackflixHub


async def async_setup_entry(hass: HomeAssistant, entry: SmackflixConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    hub = entry.runtime_data
    add_for_each_device(
        hass,
        hub,
        entry.entry_id,
        lambda device: [SmackflixEvent(hub, device)],
        async_add_entities,
        entry.async_on_unload,
    )


class SmackflixEvent(SmackflixEntity, EventEntity):
    _attr_translation_key = "smackflix"

    def __init__(self, hub: SmackflixHub, device: Device) -> None:
        super().__init__(hub, device)
        self._attr_unique_id = f"{device.agent_id}_event"
        self._attr_event_types = DOWNLOADER_EVENT_TYPES if device.downloader else PC_EVENT_TYPES

    async def async_added_to_hass(self) -> None:
        @callback
        def on_event(event: dict[str, Any]) -> None:
            if event.get("type") in self.event_types:
                self._trigger_event(event["type"], {key: value for key, value in event.items() if key != "type"})
                self.async_write_ha_state()

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_EVENT.format(entry_id=self.hub.entry_id, agent_id=self.device.agent_id),
                on_event,
            )
        )
