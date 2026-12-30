"""Sensor platform for ViCare Extras."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from math import isfinite
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ExtrasDevice, ViCareExtrasConfigEntry, ViCareExtrasCoordinator
from .cost_sensors import cost_sensors
from .descriptions import Spec
from .entity import (
    ViCareExtrasBaseEntity,
    ViCareExtrasEntity,
    async_add_dynamic_entities,
    device_specs,
)

# Read-only: values come from the coordinator.
PARALLEL_UPDATES = 0


def _entities(coordinator: ViCareExtrasCoordinator, dev: ExtrasDevice) -> Iterable[Entity]:
    for spec in device_specs(coordinator, dev):
        if spec.platform == "sensor":
            yield ViCareExtrasSensor(coordinator, dev, spec)
    yield ViCareExtrasApiDataSensor(coordinator, dev)
    yield from cost_sensors(coordinator, dev)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ViCareExtrasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_dynamic_entities(entry, async_add_entities, _entities)


class ViCareExtrasSensor(ViCareExtrasEntity, SensorEntity):
    """A sensor for one feature property."""

    def __init__(
        self, coordinator: ViCareExtrasCoordinator, device: ExtrasDevice, spec: Spec
    ) -> None:
        super().__init__(coordinator, device, spec)
        self._attr_native_unit_of_measurement = spec.unit
        if spec.device_class:
            self._attr_device_class = SensorDeviceClass(spec.device_class)
        if spec.state_class:
            self._attr_state_class = SensorStateClass(spec.state_class)

    @property
    def native_value(self) -> Any:
        value = self._raw_value()
        # Also what was worked out from huge numbers: Home Assistant refuses it.
        return None if isinstance(value, float) and not isfinite(value) else value


class ViCareExtrasApiDataSensor(ViCareExtrasBaseEntity, SensorEntity):
    """When the core integration last fetched this device's data from the API.

    Replaces the former per-entity attribute api_data_from: one entity that
    changes per poll instead of every entity of the device. Stays available
    while the data is stale, so it shows since when nothing arrived.
    """

    _attr_translation_key = "api_data_from"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ViCareExtrasCoordinator, device: ExtrasDevice) -> None:
        super().__init__(coordinator, device, "api_data_from")

    @property
    def _cache_time(self) -> datetime | None:
        dev = (self.coordinator.data or {}).get(self._identifier)
        return dev.cache_time if dev else None

    @property
    def available(self) -> bool:
        return super().available and self._cache_time is not None

    @property
    def native_value(self) -> datetime | None:
        cache_time = self._cache_time
        # PyViCare stores a naive datetime.now() (local time of the HA
        # process); astimezone() attaches that local zone. Aware values are
        # passed through unchanged in meaning.
        return cache_time.astimezone() if cache_time else None
