"""Sensors with the gas costs of one device, worked out by gas_tracker.py.

Only there while at least one gas tariff is entered. They have no state class:
the costs are already in the long-term statistics, as daily values that follow
a corrected price. A second statistic made from these states would not.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity

from .coordinator import ExtrasDevice, ViCareExtrasCoordinator
from .entity import ViCareExtrasBaseEntity
from .gas_costs import HISTORY, Period, month_label
from .gas_diary import gas_unit

# Key suffix -> (period, whether it is the running one)
PERIODS = {
    "previous_day": ("day", False),
    "previous_month": ("month", False),
    "previous_year": ("year", False),
    "current_month": ("month", True),
    "current_year": ("year", True),
}


def gas_cost_keys(coordinator: ViCareExtrasCoordinator, device: ExtrasDevice) -> set[str]:
    """Unique-id keys of the cost sensors this device gets."""
    tracker = coordinator.gas
    if tracker is None or not tracker.tariffs or gas_unit(device.features) is None:
        return set()
    return {f"gas_cost_{suffix}" for suffix in PERIODS}


def gas_cost_sensors(
    coordinator: ViCareExtrasCoordinator, device: ExtrasDevice
) -> Iterable[GasCostSensor]:
    keys = gas_cost_keys(coordinator, device)
    for suffix, (period, running) in PERIODS.items():
        if f"gas_cost_{suffix}" in keys:
            yield GasCostSensor(coordinator, device, suffix, period, running)


def _label(period: str, running: bool, today: date) -> str:
    """Name of the running or the previous period, as in the gas history sensors."""
    if period == "day":
        return (today if running else today - timedelta(days=1)).isoformat()
    if period == "month":
        return month_label(today if running else today.replace(day=1) - timedelta(days=1))
    return str(today.year if running else today.year - 1)


class GasCostSensor(ViCareExtrasBaseEntity, SensorEntity):
    """Cost of all gas of a device in one period, including the standing charge."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset({"history"})

    def __init__(
        self,
        coordinator: ViCareExtrasCoordinator,
        device: ExtrasDevice,
        suffix: str,
        period: str,
        running: bool,
    ) -> None:
        super().__init__(coordinator, device, f"gas_cost_{suffix}")
        self._attr_translation_key = f"gas_cost_{suffix}"
        self._attr_native_unit_of_measurement = coordinator.hass.config.currency
        self._period = period
        self._running = running

    async def async_added_to_hass(self) -> None:
        """Write the state when the costs were worked out, not when the core polled."""
        await super().async_added_to_hass()
        if self.coordinator.gas is not None:
            self.async_on_remove(self.coordinator.gas.async_add_listener(self.async_write_ha_state))

    def _all(self) -> dict[str, Period]:
        """Every known period of this kind, oldest first."""
        tracker = self.coordinator.gas
        periods = tracker.periods.get(self._identifier) if tracker is not None else None
        values: dict[str, Period] = getattr(periods, self._period) if periods is not None else {}
        return values

    def _current_label(self) -> str | None:
        tracker = self.coordinator.gas
        return _label(self._period, self._running, tracker.today) if tracker is not None else None

    @property
    def native_value(self) -> float | None:
        value = self._all().get(self._current_label() or "")
        return round(value.cost, 2) if value is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        label, periods = self._current_label(), self._all()
        attrs: dict[str, Any] = {"period": label}
        if label is None:
            return attrs
        if (value := periods.get(label)) is not None:
            device = self.coordinator.gas.diary.devices[self._identifier] if self.coordinator.gas else None
            attrs |= {
                "gas": round(value.quantity, 2),
                "gas_unit": device.unit if device else None,
                "energy_kwh": round(value.kwh, 1),
                "energy_cost": round(value.energy, 2),
                "standing_charge": round(value.standing, 2),
                "heating_cost": round(value.heating, 2),
                "hot_water_cost": round(value.hot_water, 2),
                "estimated_days": value.estimated_days,
                "missing_days": value.missing_days,
            }
        if not self._running:
            closed = [(name, p) for name, p in periods.items() if name <= label]
            attrs["history"] = {
                name: {
                    "cost": round(p.cost, 2),
                    "estimated": p.estimated,
                    **({"missing_days": p.missing_days} if p.missing_days else {}),
                }
                for name, p in closed[-HISTORY[self._period]:]
            }
        return attrs
