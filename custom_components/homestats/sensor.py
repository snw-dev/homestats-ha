"""One sensor per metrics series (metric name + entity)."""
from __future__ import annotations

from datetime import datetime, timezone

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import Sample, human_name, map_unit, state_class_for
from .const import DOMAIN
from .coordinator import HomestatsCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: HomestatsCoordinator = entry.runtime_data
    known: set[str] = set()

    def add_new() -> None:
        new = [
            (key, HomestatsSensor(coordinator, key, sample, entry.entry_id))
            for key, sample in coordinator.data.items()
            if key not in known
        ]
        if new:
            known.update(key for key, _ in new)
            async_add_entities([entity for _, entity in new])

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class HomestatsSensor(CoordinatorEntity[HomestatsCoordinator], SensorEntity):
    _attr_has_entity_name = False

    def __init__(
        self, coordinator: HomestatsCoordinator, key: str, sample: Sample, entry_id: str
    ) -> None:
        super().__init__(coordinator)
        self._key = key
        device_class, unit = map_unit(sample.unit)
        self._attr_name = human_name(sample.name, sample.entity)
        self._attr_unique_id = f"{entry_id}:{key}"
        self._attr_native_unit_of_measurement = unit
        if device_class:
            self._attr_device_class = device_class
        self._attr_state_class = state_class_for(sample.kind)
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="HomeStats",
            manufacturer="SNW Labs",
            model="HomeStats collector",
            configuration_url=coordinator.base_url,
        )

    @property
    def native_value(self) -> float | None:
        sample = self.coordinator.data.get(self._key)
        return None if sample is None else sample.value

    @property
    def extra_state_attributes(self) -> dict | None:
        sample = self.coordinator.data.get(self._key)
        if sample is None:
            return None
        return {
            "metric": sample.name,
            "entity": sample.entity or None,
            "sampled_at": datetime.fromtimestamp(sample.ts, tz=timezone.utc).isoformat(),
        }
