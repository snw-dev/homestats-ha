"""HomeStats integration: pushes Home Assistant's hardware stats to a target.

With the HomeStats collector as target it also pulls the collector's metrics
back as sensors; other targets (Pushgateway, InfluxDB, webhook) are push-only.
"""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .client import TARGET_HOMESTATS
from .const import CONF_TARGET, DOMAIN
from .coordinator import HomestatsCoordinator
from .pusher import async_start_pusher

PLATFORMS = ["sensor"]
_LOGGER = logging.getLogger(__name__)


def _pulls(entry: ConfigEntry) -> bool:
    return entry.data.get(CONF_TARGET, TARGET_HOMESTATS) == TARGET_HOMESTATS


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if _pulls(entry):
        coordinator = HomestatsCoordinator(hass, entry)
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    await async_start_pusher(hass, entry)
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if not _pulls(entry):
        return True
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
