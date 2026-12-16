"""Polls GET /api/v1/metrics and keeps the latest sample per series."""
from __future__ import annotations

import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)

from .client import ApiError, Sample, Unauthorized, Unreachable, fetch_latest
from .const import CONF_NAME_FILTER, CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)


class HomestatsCoordinator(DataUpdateCoordinator[dict[str, Sample]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.base_url = entry.data["url"]
        interval = entry.options.get(
            CONF_SCAN_INTERVAL, entry.data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        super().__init__(
            hass, _LOGGER, name=DOMAIN, update_interval=timedelta(seconds=int(interval))
        )

    async def _async_update_data(self) -> dict[str, Sample]:
        session = async_get_clientsession(self.hass)
        name_filter = self.entry.options.get(
            CONF_NAME_FILTER, self.entry.data.get(CONF_NAME_FILTER, "")
        )
        try:
            samples = await fetch_latest(
                session, self.base_url, self.entry.data.get("token", ""), name_filter
            )
        except Unauthorized as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (Unreachable, ApiError) as err:
            raise UpdateFailed(str(err)) from err
        return {s.key: s for s in samples}
