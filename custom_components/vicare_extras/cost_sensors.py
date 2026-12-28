"""Sensors with the costs of one device, worked out by cost_tracker.py.

Only there while at least one tariff of the kind of energy is entered. They have no state class:
the costs are already in the long-term statistics, as daily values that follow
a corrected price. A second statistic made from these states would not.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity

from .coordinator import ExtrasDevice, ViCareExtrasCoordinator
from .cost_kinds import ELECTRICITY_COSTS
from .costs import HISTORY, M3, Period, month_label, season_label
from .entity import ViCareExtrasBaseEntity
from .tariffs import metered_devices

if TYPE_CHECKING:
    from .cost_tracker import CostTracker

# Key suffix -> (period, whether it is the running one)
PERIODS = {
    "previous_day": ("day", False),
    "previous_month": ("month", False),
    "previous_year": ("year", False),
    "current_month": ("month", True),
    "current_year": ("year", True),
}
# Only with a month the heating season starts with
SEASONS = {
    "current_season": ("season", True),
    "previous_season": ("season", False),
}


def _trackers(coordinator: ViCareExtrasCoordinator, device: ExtrasDevice) -> Iterable[CostTracker]:
    """The kinds of energy with a tariff that the device reports, or that a meter counts for it."""
    for tracker in coordinator.costs.values():
        # By what is entered, not by what could be loaded: the sensors stay while a file cannot be read.
        metered = tracker.kind is ELECTRICITY_COSTS and device.identifier in metered_devices(coordinator.config_entry)
        if tracker.tariffs and (tracker.kind.unit(device.features) is not None or metered):
            yield tracker


def _periods(tracker: CostTracker) -> dict[str, tuple[str, bool]]:
    return PERIODS if tracker.season_start is None else PERIODS | SEASONS


def cost_keys(coordinator: ViCareExtrasCoordinator, device: ExtrasDevice) -> set[str]:
    """Unique-id keys of the cost sensors this device gets."""
    return {
        f"{tracker.kind.name}_cost_{suffix}"
        for tracker in _trackers(coordinator, device)
        for suffix in _periods(tracker)
    }


def cost_sensors(coordinator: ViCareExtrasCoordinator, device: ExtrasDevice) -> Iterable[CostSensor]:
    for tracker in _trackers(coordinator, device):
        for suffix, (period, running) in _periods(tracker).items():
            yield CostSensor(coordinator, device, tracker, suffix, period, running)


def period_label(period: str, running: bool, today: date, season_start: int | None = None) -> str:
    """Name of the running or the previous period, as in the history sensors."""
    if period == "season" and season_start is not None:
        # The first of a month, so the year before has that day too.
        first = today.replace(day=1)
        return season_label(first if running else first.replace(year=first.year - 1), season_start)
    if period == "day":
        return (today if running else today - timedelta(days=1)).isoformat()
    if period == "month":
        return month_label(today if running else today.replace(day=1) - timedelta(days=1))
    return str(today.year if running else today.year - 1)


class CostSensor(ViCareExtrasBaseEntity, SensorEntity):
    """Cost of all a device used in one period, including any standing charge."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset({"history"})

    def __init__(
        self,
        coordinator: ViCareExtrasCoordinator,
        device: ExtrasDevice,
        tracker: CostTracker,
        suffix: str,
        period: str,
        running: bool,
    ) -> None:
        key = f"{tracker.kind.name}_cost_{suffix}"
        super().__init__(coordinator, device, key)
        self._attr_translation_key = key
        self._attr_native_unit_of_measurement = coordinator.hass.config.currency
        self._tracker = tracker
        self._period = period
        self._running = running

    async def async_added_to_hass(self) -> None:
        """Write the state when the costs were worked out, not when the core polled."""
        await super().async_added_to_hass()
        self.async_on_remove(self._tracker.async_add_listener(self.async_write_ha_state))

    def _all(self) -> dict[str, Period]:
        """Every known period of this kind, oldest first."""
        periods = self._tracker.periods.get(self._identifier)
        values: dict[str, Period] = getattr(periods, self._period) if periods is not None else {}
        return values

    def _current_label(self) -> str:
        return period_label(self._period, self._running, self._tracker.today, self._tracker.season_start)

    @property
    def native_value(self) -> float | None:
        value = self._all().get(self._current_label())
        return round(value.cost, 2) if value is not None else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        label, periods = self._current_label(), self._all()
        attrs: dict[str, Any] = {"period": label}
        if (value := periods.get(label)) is not None:
            kind = self._tracker.kind
            if M3 in kind.steps:
                attrs |= {
                    kind.name: round(value.quantity, 2),
                    f"{kind.name}_unit": self._tracker.diary.devices[self._identifier].unit,
                }
            attrs["energy_kwh"] = round(value.kwh, 1)
            if kind.standing_charge:
                attrs |= {
                    "energy_cost": round(value.energy, 2),
                    "standing_charge": round(value.standing, 2),
                }
            # Electricity of a device that only reports a total, like the auxiliary
            # power of a gas boiler, is no heating or hot water.
            # A meter tells them apart by what the device was doing, on the days it
            # counted. Not for a device that never says whether it heats hot water.
            meters = self._tracker.meters
            meter = meters.meters.get(self._identifier) if meters is not None else None
            log = meters.logs.get(self._identifier) if meters is not None else None
            told = log is not None and any(state is not None for _, state in log.entries)
            split = (
                not kind.careful
                or (meter is not None and value.metered_days > 0 and told)
                or self._tracker.diary.devices[self._identifier].splits()
            )
            attrs |= {
                "heating_cost": round(value.heating, 2) if split else None,
                "hot_water_cost": round(value.hot_water, 2) if split else None,
                "estimated_days": value.estimated_days,
                "missing_days": value.missing_days,
            }
            if self._tracker.prices is not None:
                # Only with a tariff that takes its price from a sensor.
                attrs["price_source"] = (
                    "fixed"
                    if not value.sensor_price_days
                    else "sensor"
                    if value.sensor_price_days == value.days
                    else "mixed"
                )
            if meter is not None:
                # Only with a meter of this device.
                attrs |= {
                    "energy_source": (
                        "viessmann"
                        if not value.metered_days
                        else "meter"
                        if value.metered_days == value.days
                        else "mixed"
                    ),
                    "metered_days": value.metered_days,
                    "includes_heating_rod": meter.with_rod,
                }
                if meter.rod_meter is not None:
                    attrs |= {
                        "heating_rod_kwh": round(value.rod_kwh, 1),
                        "heating_rod_cost": round(value.rod_cost, 2),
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
