"""Binary sensor platform for ViCare Extras."""

from __future__ import annotations

from collections.abc import Iterable

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import ExtrasDevice, ViCareExtrasConfigEntry, ViCareExtrasCoordinator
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
    if dev.features:
        for spec in device_specs(coordinator, dev):
            if spec.platform == "binary_sensor":
                yield ViCareExtrasBinarySensor(coordinator, dev, spec)
    if dev.online is not None:
        yield ViCareExtrasConnectionSensor(coordinator, dev)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ViCareExtrasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    # A device can be offline and without features when Home Assistant starts.
    async_add_dynamic_entities(entry, async_add_entities, _entities, without_features=True)


class ViCareExtrasBinarySensor(ViCareExtrasEntity, BinarySensorEntity):
    """A binary sensor for one boolean feature property."""

    def __init__(
        self, coordinator: ViCareExtrasCoordinator, device: ExtrasDevice, spec: Spec
    ) -> None:
        super().__init__(coordinator, device, spec)
        if spec.device_class:
            self._attr_device_class = BinarySensorDeviceClass(spec.device_class)

    @property
    def is_on(self) -> bool | None:
        value = self._raw_value()
        return None if value is None else bool(value)


class ViCareExtrasConnectionSensor(ViCareExtrasBaseEntity, BinarySensorEntity):
    """Whether the gateway reports the device as online.

    Available without the features of the device: they may be gone while it is
    offline.
    """

    _attr_translation_key = "connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: ViCareExtrasCoordinator, device: ExtrasDevice) -> None:
        super().__init__(coordinator, device, "connection")

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        dev = (self.coordinator.data or {}).get(self._identifier)
        return dev.online if dev else None
