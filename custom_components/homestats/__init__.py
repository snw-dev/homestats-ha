"""HomeStats integration: pushes Home Assistant's hardware stats to a target.

Push only: Home Assistant -> HomeStats collector, Pushgateway, InfluxDB or a
webhook. Nothing is pulled back into Home Assistant.
"""
from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .pusher import async_start_pusher


def _remove_pulled_sensors(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete sensors/devices left by versions before 1.5 that pulled metrics."""
    ent_reg = er.async_get(hass)
    for ent in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        ent_reg.async_remove(ent.entity_id)
    dev_reg = dr.async_get(hass)
    for dev in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        dev_reg.async_remove_device(dev.id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    _remove_pulled_sensors(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await async_start_pusher(hass, entry)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
