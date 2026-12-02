"""What every Smackflix entity shares: its device and how new devices reach each platform."""

from __future__ import annotations

from collections.abc import Callable

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, SIGNAL_NEW_DEVICE, SIGNAL_UPDATE
from .hub import Device, SmackflixHub


def add_for_each_device(
    hass: HomeAssistant,
    hub: SmackflixHub,
    entry_id: str,
    make: Callable[[Device], list[Entity]],
    async_add_entities: Callable[[list[Entity]], None],
    on_unload: Callable[[Callable[[], None]], None],
) -> None:
    """Adds make(device)'s entities for the devices found so far and those found later."""
    entities: list[Entity] = []
    for device in list(hub.devices.values()):
        entities.extend(make(device))
    if entities:
        async_add_entities(entities)

    @callback
    def new_device(device: Device) -> None:
        async_add_entities(make(device))

    on_unload(async_dispatcher_connect(hass, SIGNAL_NEW_DEVICE.format(entry_id=entry_id), new_device))


class SmackflixEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, hub: SmackflixHub, device: Device) -> None:
        self.hub = hub
        self.device = device
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.agent_id)},
            name=device.name,
            manufacturer="Smackflix",
            model="Downloader" if device.downloader else "PC",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                SIGNAL_UPDATE.format(entry_id=self.hub.entry_id, agent_id=self.device.agent_id),
                self.async_write_ha_state,
            )
        )
