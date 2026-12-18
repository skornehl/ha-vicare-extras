"""A gas boiler behind a fake core ViCare entry, with a clock the tests set (needs the test harness)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.components.recorder.tasks import SynchronizeTask
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.const import DOMAIN, SUBENTRY_GAS_TARIFF, VICARE_DOMAIN

from .common import FakeCoreCoordinator, feature, num

IDENT = "7633_dev_1"
QUERY_START = datetime(2020, 1, 1, tzinfo=dt_util.UTC)


def local(day: date, hour: int = 12, minute: int = 0) -> datetime:
    """A local time of `day` in Home Assistant's time zone."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt_util.get_default_time_zone())


def array(values: list[float | None], unit: str) -> dict[str, Any]:
    return {"type": "array", "value": list(values), "unit": unit}


def consumption(
    name: str,
    now: datetime,
    day: list[float | None],
    month: list[float] | None = None,
    year: list[float] | None = None,
    unit: str = "cubicMeter",
) -> dict[str, Any]:
    """One consumption feature with its arrays, newest value first."""
    properties = {"day": array(day, unit)}
    if month is not None:
        properties["month"] = array(month, unit)
    if year is not None:
        properties["year"] = array(year, unit)
    return feature(name, properties, timestamp=dt_util.as_utc(now).isoformat().replace("+00:00", "Z"))


class Boiler:
    """The core's side: features and fetch time of one or more devices."""

    def __init__(self, count: int = 1) -> None:
        self.core = FakeCoreCoordinator()
        self.devices = [self._device(n) for n in range(1, count + 1)]

    def _device(self, number: int) -> SimpleNamespace:
        service = SimpleNamespace(_cache={"data": []}, _cacheTime=None)
        config = SimpleNamespace(
            getConfig=lambda: SimpleNamespace(serial="7633"),
            getModel=lambda: "E3_Vitodens_200",
            getId=lambda: "0",
        )
        return SimpleNamespace(
            api=SimpleNamespace(service=service, setProperty=lambda *args: None),
            config=config,
            serial=f"dev-{number}",
            coordinator=self.core,
        )

    def report(self, features: list[dict[str, Any]], now: datetime, device: int = 0) -> None:
        service = self.devices[device].api.service
        service._cache = {"data": features}
        # With a time zone, so the result does not depend on the one of the computer.
        service._cacheTime = dt_util.as_utc(now)


def add_core_entry(hass, boiler: Boiler) -> MockConfigEntry:
    hass.config.components.add("vicare")
    vicare = MockConfigEntry(domain=VICARE_DOMAIN)
    vicare.add_to_hass(hass)
    vicare.mock_state(hass, ConfigEntryState.LOADED)
    vicare.runtime_data = SimpleNamespace(devices=boiler.devices)
    return vicare


def add_extras_entry(hass, options: dict[str, Any] | None = None, **kw: Any) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, options=options or {}, minor_version=2, entry_id="extras_entry", **kw
    )
    entry.add_to_hass(hass)
    return entry


async def settle(hass) -> None:
    """Wait for the background work of the integration and for the recorder.

    Recorder.async_block_till_done does not wait for a job that has left the
    queue but is not finished.
    """
    for _ in range(3):
        await hass.async_block_till_done(wait_background_tasks=True)
        done = hass.loop.create_future()
        get_instance(hass).queue_task(SynchronizeTask(done))
        await done


async def rows(hass, sid: str, period: str = "hour", types: set[str] | None = None) -> list[dict[str, Any]]:
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, QUERY_START, None, {sid}, period, None, types or {"state", "sum"}
    )
    return [
        {**row, "day": dt_util.as_local(dt_util.utc_from_timestamp(row["start"])).date()}
        for row in result.get(sid, [])
    ]


async def changes(hass, sid: str, period: str = "day") -> dict[str, float]:
    """Local start date of each period -> what the statistic grew in it, as the dashboards show it."""
    return {
        row["day"].isoformat(): round(row["change"], 4) for row in await rows(hass, sid, period, {"change"})
    }


def entity_id(hass, key: str, ident: str = IDENT) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{ident}-extras-{key}")


class House:
    """What the house really burned per day; the lists and the core sensors are made from it."""

    def __init__(
        self,
        gas: Callable[[date], tuple[float, float]],
        built: date = date(2020, 1, 1),
        circuits: tuple[str, ...] = ("heating", "dhw"),
        extra: float = 0.0,
        prefix: str = "heating.gas.consumption.",
    ) -> None:
        """`circuits`: which lists the device has; `extra`: gas a fuel cell burns on top."""
        self._prefix = prefix
        self._gas = gas
        self._built = built
        self._circuits = circuits
        self._extra = extra

    def used(self, day: date) -> tuple[float, float, float]:
        """Heating, hot water and all gas of a day."""
        heating, hot_water = self._gas(day)[:2] if day >= self._built else (0.0, 0.0)
        return heating, hot_water, heating + hot_water + (self._extra if day >= self._built else 0.0)

    def _sum(self, first: date, last: date, circuit: int) -> float:
        days = (last - first).days + 1
        return round(sum(self.used(first + timedelta(days=i))[circuit] for i in range(days)), 3)

    def features(self, now: datetime, unit: str = "cubicMeter", summary: bool = False) -> list[dict[str, Any]]:
        """Day, month and year list as Viessmann shows them at `now`.

        A tenth of today's gas is burned at noon. Two polls on different days
        need different hours: a list that looks the same is not trusted.
        """
        today, hour = dt_util.as_local(now).date(), dt_util.as_local(now).hour
        share = 0.1 if hour == 12 else hour / 25
        out = []
        for circuit, name in enumerate(("heating", "dhw", "total")):
            if name not in self._circuits:
                continue
            running = round(self.used(today)[circuit] * share, 3)
            day = [running, *(self.used(today - timedelta(days=i))[circuit] for i in range(1, 8))]
            month, first = [], today.replace(day=1)
            month.append(round(self._sum(first, today - timedelta(days=1), circuit) + running, 3))
            for _ in range(12):
                last = first - timedelta(days=1)
                first = last.replace(day=1)
                month.append(self._sum(first, last, circuit))
            year = [
                round(self._sum(date(today.year, 1, 1), today - timedelta(days=1), circuit) + running, 3),
                self._sum(date(today.year - 1, 1, 1), date(today.year - 1, 12, 31), circuit),
            ]
            if not summary:
                out.append(consumption(f"{self._prefix}{name}", now, day, month, year, unit))
            else:
                out.append(
                    feature(
                        f"{self._prefix}summary.{name}",
                        {"currentDay": num(running, unit)},
                        timestamp=dt_util.as_utc(now).isoformat(),
                    )
                )
        if self._extra:
            out.append(feature("heating.fuelCell.statistics", {"operationHours": num(1)}))
        return out

    def counter(
        self, first: date, last: date, circuit: int = 0, share: float = 1.0, start: float = 0.0
    ) -> dict[datetime, tuple[float, float]]:
        """Hourly (state, sum) of a "today" counter of the core, as the recorder has them.

        `share`: how much of each day the sensor saw before midnight.
        """
        rows: dict[datetime, tuple[float, float]] = {}
        total, day = start, first
        while day <= last:
            begin, end = dt_util.as_utc(local(day, 0)), dt_util.as_utc(local(day + timedelta(days=1), 0))
            hours = round((end - begin).total_seconds() / 3600)
            used = self.used(day)[circuit] * share
            for hour in range(hours):
                state = used * (hour + 1) / hours
                rows[begin + timedelta(hours=hour)] = (round(state, 4), round(total + state, 4))
            total += used
            day += timedelta(days=1)
        return rows


CORE_IDS = {
    "gas_consumption_heating_today": "sensor.core_heating_today",
    "hotwater_gas_consumption_today": "sensor.core_hot_water_today",
    "gas_summary_consumption_heating_currentday": "sensor.core_heating_current_day",
    "hotwater_gas_summary_consumption_heating_currentday": "sensor.core_hot_water_current_day",
    "gas_consumption_total_today": "sensor.core_total_today",
    "energy_summary_consumption_heating_currentday": "sensor.core_power_heating",
    "energy_dhw_summary_consumption_heating_currentday": "sensor.core_power_hot_water",
    "power consumption today": "sensor.core_power_total",
}


def add_core_sensor(
    hass,
    vicare: MockConfigEntry,
    key: str,
    rows: dict[datetime, tuple[float, float]],
    unit: str = "m³",
    ident: str = IDENT,
) -> str:
    """A "today" sensor of the core with its long-term statistic."""
    entity = er.async_get(hass).async_get_or_create(
        "sensor", VICARE_DOMAIN, f"{ident}-{key}", config_entry=vicare,
        suggested_object_id=CORE_IDS[key].removeprefix("sensor."),
    )
    metadata = StatisticMetaData(
        mean_type=StatisticMeanType.NONE, has_sum=True, name=None, source="recorder",
        statistic_id=entity.entity_id, unit_class={"m³": "volume", "ft³": "volume", "kWh": "energy"}[unit],
        unit_of_measurement=unit,
    )
    async_import_statistics(
        hass, metadata, [StatisticData(start=s, state=state, sum=total) for s, (state, total) in rows.items()]
    )
    return entity.entity_id


def tariff(valid_from: str, price: float = 0.1, factor: float = 10.0, standing: float = 365.0) -> dict[str, Any]:
    """A tariff as a config subentry."""
    data = {"valid_from": valid_from, "calorific_value": factor, "price": price, "standing_charge": standing}
    return {
        "data": data, "subentry_type": SUBENTRY_GAS_TARIFF, "title": valid_from,
        "unique_id": f"gas_tariff_{valid_from}", "subentry_id": f"tariff_{valid_from}",
    }


def add_gas_statistic(hass, sid: str, days: dict[date, float], unit: str = "m³") -> None:
    """Rows of our own gas statistic, as an earlier release wrote them."""
    total, data = 0.0, []
    for day, value in sorted(days.items()):
        total = round(total + value, 3)
        data.append(StatisticData(start=local(day, 0), state=value, sum=total))
    metadata = StatisticMetaData(
        mean_type=StatisticMeanType.NONE, has_sum=True, name="E3 Vitodens 200 gas (daily, Viessmann)",
        source=DOMAIN, statistic_id=sid, unit_class={"m³": "volume", "kWh": "energy"}[unit],
        unit_of_measurement=unit,
    )
    async_add_external_statistics(hass, metadata, data)
