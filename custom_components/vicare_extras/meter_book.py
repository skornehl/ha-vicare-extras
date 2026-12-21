"""Reads the meters of the heat pumps from the recorder and keeps what they counted per day.

A meter is entered per device (config subentry `electricity_meter`): an energy
sensor, or a power sensor, of Home Assistant, and optionally one of the
heating rod. From the first full day on (`since`) its days replace Viessmann's
own values in the costs (cost_tracker.py).

The recorder has a row for every five minutes of a sensor with statistics,
and keeps them for some days (10 by default). Every pass, at most every five
minutes, reads the running day again, and yesterday until shortly after
midnight; a day whose last windows are still missing stays open until the
meter is back. What a day came to is stored (electricity_file.py).

Whether a window was heating or hot water comes from the log of
`heating.dhw.charging`, written here with every look at the device.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_metadata, statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .coordinator import ExtrasDevice
from .descriptions import prop
from .electricity_file import UNREADABLE, ElectricityFile
from .meter import (
    GAP,
    NO_PRICE,
    NOT_OVER,
    WINDOW,
    ChargingLog,
    MeterConfig,
    MeterDay,
    Row,
    energy_windows,
    expected_windows,
    meter_days,
    power_windows,
)
from .costs import Tariff, tariff_on
from .price_book import READ_BACK, READ_EVERY, SETTLED_AFTER, async_price_line, day_start

_LOGGER = logging.getLogger(__name__)

CHARGING = "heating.dhw.charging"
# A meter without a row for this long is reported (repair issue).
SILENT_AFTER = timedelta(hours=3)
# The share of its five minutes a day needs for the meter to stand for it.
MOST = 0.9
ENERGY, POWER = "energy", "power"
UNITS = {ENERGY: "kWh", POWER: "kW"}


@dataclass(slots=True)
class DeviceDay:
    """One day of a device: its meter, and the meter of its heating rod if it has one."""

    meter: MeterDay
    rod: MeterDay | None = None
    # The price sensor and replacement price its windows were priced with, see
    # price_mark; None: a fixed price, or none
    priced_by: str | None = None
    # The sensors that counted it: the meter, and that of the heating rod.
    # After the meter was changed to another sensor, the day is theirs still.
    counted_by: str | None = None
    rod_by: str | None = None

    @property
    def reasons(self) -> set[str]:
        return self.meter.reasons | (self.rod.reasons if self.rod is not None else set())

    def dump(self) -> dict[str, Any]:
        return {
            "meter": self.meter.dump(),
            **({"rod": self.rod.dump()} if self.rod is not None else {}),
            **({"priced_by": self.priced_by} if self.priced_by is not None else {}),
            **({"by": [self.counted_by, self.rod_by]} if self.counted_by is not None else {}),
        }

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> DeviceDay:
        counted_by, rod_by = data.get("by") or (None, None)
        return cls(
            MeterDay.load(data["meter"]),
            MeterDay.load(data["rod"]) if "rod" in data else None,
            data.get("priced_by"),
            counted_by,
            rod_by,
        )


@dataclass(slots=True)
class _Read:
    """The days of one device and how far the recorder was read for them."""

    days: dict[date, DeviceDay] = field(default_factory=dict)
    # Closed days the recorder had no row for: not asked for again
    empty: set[date] = field(default_factory=set)
    until: datetime | None = None
    # The price mark a kept day was last asked for again with, from the
    # sensors that counted it: not asked with the same one every time
    tried: dict[date, str] = field(default_factory=dict)


def price_mark(tariff: Tariff | None) -> str | None:
    """What the costs per five minutes of a day depend on: the sensor of its tariff and the replacement price.

    None for a fixed price: such a day costs its quantity × the price.
    """
    if tariff is None or tariff.price_entity is None:
        return None
    return f"{tariff.price_entity}@{tariff.price:g}"


def charging(device: ExtrasDevice | None) -> bool | None:
    """Whether the device heats hot water right now; None without current data."""
    feature = device.features.get(CHARGING) if device is not None else None
    value = prop(feature, "active") if feature is not None else None
    return value if isinstance(value, bool) else None


class MeterBook:
    """The stored days by device, and the log of hot water charging."""

    def __init__(
        self, hass: HomeAssistant, file: ElectricityFile, meters: list[MeterConfig], tariffs: list[Tariff]
    ) -> None:
        self.hass = hass
        self._tariffs = tariffs
        self._file = file
        self.meters = {meter.device: meter for meter in meters}
        self._read: dict[str, _Read] = {}
        self.logs: dict[str, ChargingLog] = {}
        # Meters that have no rows: not there, without statistics, or silent
        self.silent: set[str] = set()
        # Counts the changes, so the costs know when to be worked out again.
        self.revision = 0
        self._checked: datetime | None = None
        try:
            if file.readable:
                for identifier, stored in file.data.get("meters", {}).items():
                    self._read[identifier] = _Read(
                        {date.fromisoformat(day): DeviceDay.load(value) for day, value in stored["days"].items()},
                        {date.fromisoformat(day) for day in stored["empty"]},
                        datetime.fromisoformat(stored["read"]),
                    )
                for identifier, stored in file.data.get("charging", {}).items():
                    self.logs[identifier] = ChargingLog(
                        [(datetime.fromisoformat(at), state) for at, state in stored["log"]],
                        datetime.fromisoformat(stored["seen"]),
                    )
        except UNREADABLE:
            file.unreadable()
            self._read, self.logs = {}, {}
        # A device whose meter was removed, and days from before a meter was entered anew: never counted again.
        self._read = {identifier: read for identifier, read in self._read.items() if identifier in self.meters}
        self.logs = {identifier: log for identifier, log in self.logs.items() if identifier in self.meters}
        for identifier, read in self._read.items():
            since = self.meters[identifier].since
            read.days = {day: value for day, value in read.days.items() if day >= since}
            read.empty = {day for day in read.empty if day >= since}
        file.keep("meters", self._dump_meters)
        file.keep("charging", self._dump_logs)

    @property
    def readable(self) -> bool:
        return self._file.readable

    def days(self, identifier: str) -> Mapping[date, DeviceDay]:
        """The days of a device that count: from the first full day of its meter on."""
        meter, read = self.meters.get(identifier), self._read.get(identifier)
        if meter is None or read is None:
            return {}
        return {day: value for day, value in read.days.items() if day >= meter.since}

    def counted(self, identifier: str) -> Mapping[date, DeviceDay]:
        """The days the meter stands for: not those it has too little of.

        A day that is over with fewer than MOST of its five minutes, and the
        running day while the meter is silent: the meter would say too little,
        so Viessmann's values count for them, as an estimate. An energy meter
        that comes back makes up for it, and the day is its own again.
        """
        meter, days = self.meters.get(identifier), self.days(identifier)
        if meter is None or self._checked is None:
            return days
        today = dt_util.as_local(self._checked).date()
        return {
            day: value
            for day, value in days.items()
            if (
                meter.meter not in self.silent
                if day >= today
                else value.meter.windows
                >= MOST * expected_windows(day_start(day), day_start(day + timedelta(days=1)))
            )
        }

    def _dump_meters(self) -> dict[str, Any]:
        return {
            identifier: {
                "read": read.until.isoformat(),
                "empty": sorted(day.isoformat() for day in read.empty),
                "days": {day.isoformat(): value.dump() for day, value in sorted(read.days.items())},
            }
            for identifier, read in sorted(self._read.items())
            if read.until is not None
        }

    def _dump_logs(self) -> dict[str, Any]:
        return {
            identifier: {
                "seen": log.seen.isoformat(),
                "log": [[at.isoformat(), state] for at, state in log.entries],
            }
            for identifier, log in sorted(self.logs.items())
            if log.seen is not None
        }

    def note(self, now: datetime, devices: Mapping[str, ExtrasDevice]) -> None:
        """Write down what each device with a meter does right now; with every look at them."""
        now = dt_util.as_utc(now)
        for identifier in self.meters:
            device = devices.get(identifier)
            fetched = device.cache_time if device is not None else None
            at = dt_util.as_utc(fetched.astimezone()) if isinstance(fetched, datetime) else None
            if self.logs.setdefault(identifier, ChargingLog()).note(now, charging(device), at):
                self._file.changed()
            else:
                self._file.changed(save_soon=False)

    async def async_update(self, now: datetime) -> None:
        """Read what is new from the recorder, at most every READ_EVERY."""
        now = dt_util.as_utc(now)
        if not self.readable:
            return
        if self._checked is not None and timedelta() <= now - self._checked < READ_EVERY:
            return
        first_look = self._checked is None
        self._checked = now
        today = dt_util.as_local(now).date()
        # Not the oldest day the recorder keeps: the purge has taken a part of it already.
        oldest = today - min(timedelta(days=get_instance(self.hass).keep_days - 1), READ_BACK)
        silent: set[str] = set()
        for identifier, meter in sorted(self.meters.items()):
            read = self._read.setdefault(identifier, _Read())
            read.empty = {day for day in read.empty if day >= oldest}
            read.tried = {day: mark for day, mark in read.tried.items() if day >= oldest}
            open_days = [
                day
                for day in self._days(meter, today)
                if day >= oldest and (self._open(read, day) or self._other_price(read, day))
            ]
            if not open_days:
                continue
            first = min(open_days)
            log = self.logs.get(identifier) or ChargingLog()
            price, replaced = await self._async_price(first, now)
            main = await self._async_days(meter.meter, first, now, log, silent, price)
            rod = await self._async_days(meter.rod_meter, first, now, log, silent, price) if meter.rod_meter else {}
            for day in replaced:
                # Asked for the main meter first: a day only the rod has is not looked at.
                if day in main:
                    main[day].reasons.add(NO_PRICE)
            changed = False
            kept: list[date] = []
            for day in open_days:
                counted = main.get(day)
                known = read.days.get(day)
                new = None
                if counted is not None:
                    of_rod = self._rod_day(meter, rod, day, known)
                    # A day of the rod that was kept is its old sensor's still.
                    rod_by = known.rod_by if known is not None and of_rod is known.rod is not None else meter.rod_meter
                    new = DeviceDay(counted, of_rod, self._mark_on(day), meter.meter, rod_by)
                if new is None or (known is not None and new.meter.windows < known.meter.windows):
                    # What is stored stays: the recorder has less of the day now, or another sensor counts.
                    if known is not None or any(later > day for later in main):
                        # Nothing more comes for this day; without later rows the meter may still be late.
                        read.empty.add(day)
                    if known is not None:
                        kept.append(day)
                    continue
                read.empty.discard(day)
                if known != new:
                    read.days[day] = new
                    changed = True
            changed |= await self._async_price_again(read, kept, now, log, price, replaced)
            read.until = now
            self._file.changed(save_soon=changed)
            self.revision += changed
        # Which days the meter stands for depends on both, see counted().
        self.revision += first_look or silent != self.silent
        self.silent = silent

    async def _async_price_again(
        self,
        read: _Read,
        days: list[date],
        now: datetime,
        log: ChargingLog,
        price: Callable[[datetime], float | None],
        replaced: set[date],
    ) -> bool:
        """Price days again that other sensors counted than the meter has now. Whether one changed.

        A day that was kept has the costs of the price it was counted at. If
        its tariff has another sensor or replacement price now, its five
        minutes are asked from the sensors that counted it. A day they have
        less of than is stored stays as it is: it costs its quantity × the
        average price of the day then.
        """
        again: dict[tuple[str, str | None], list[date]] = {}
        for day in days:
            known, mark = read.days[day], self._mark_on(day)
            if known.counted_by is not None and mark not in (None, known.priced_by, read.tried.get(day)):
                assert mark is not None
                read.tried[day] = mark
                again.setdefault((known.counted_by, known.rod_by), []).append(day)
        changed = False
        for (counted_by, rod_by), theirs in sorted(again.items(), key=lambda item: min(item[1])):
            first = min(theirs)
            # Not the meters of now: their silence is no matter for a repair.
            main = await self._async_days(counted_by, first, now, log, set(), price)
            rod = await self._async_days(rod_by, first, now, log, set(), price) if rod_by else {}
            for day in theirs:
                known, counted, of_rod = read.days[day], main.get(day), rod.get(day)
                if counted is None or counted.windows < known.meter.windows:
                    continue
                if known.rod is not None and (of_rod is None or of_rod.windows < known.rod.windows):
                    if known.rod.windows:
                        continue
                    # Its meter never had the day: that stays so.
                    of_rod = known.rod
                if day in replaced:
                    counted.reasons.add(NO_PRICE)
                read.days[day] = DeviceDay(
                    counted, of_rod if known.rod is not None else None, self._mark_on(day), counted_by, rod_by
                )
                changed = True
        return changed

    @staticmethod
    def _days(meter: MeterConfig, today: date) -> list[date]:
        day, days = meter.since, []
        while day <= today:
            days.append(day)
            day += timedelta(days=1)
        return days

    def _sensor_on(self, day: date) -> str | None:
        tariff = tariff_on(self._tariffs, day)
        return tariff.price_entity if tariff is not None else None

    def _mark_on(self, day: date) -> str | None:
        return price_mark(tariff_on(self._tariffs, day))

    def _other_price(self, read: _Read, day: date) -> bool:
        """Whether the tariff of a day has another sensor or replacement price than the day was priced with."""
        known, mark = read.days.get(day), self._mark_on(day)
        if known is None or mark is None or known.priced_by == mark:
            return False
        # A kept day: only the sensors that counted it can say more, once for each price.
        return day not in read.empty or (known.counted_by is not None and read.tried.get(day) != mark)

    async def _async_price(
        self, first: date, now: datetime
    ) -> tuple[Callable[[datetime], float | None], set[date]]:
        """The price per kWh at a time from `first` on, and the days the replacement price was used on.

        Of the tariff of that day: its fixed price, or what its sensor showed.
        Where the sensor has no value, the replacement price of the tariff.
        """
        start = day_start(first)
        sensors = {
            sensor for day in self._days_from(first, now) if (sensor := self._sensor_on(day)) is not None
        }
        lines = {sensor: await async_price_line(self.hass, sensor, start, now) for sensor in sorted(sensors)}
        replaced: set[date] = set()

        def price(when: datetime) -> float | None:
            day = dt_util.as_local(when).date()
            tariff = tariff_on(self._tariffs, day)
            if tariff is None:
                return None
            if tariff.price_entity is None:
                return tariff.price
            shown = lines[tariff.price_entity].at(when)
            if shown is None:
                replaced.add(day)
                return tariff.price
            return shown

        return price, replaced

    @staticmethod
    def _days_from(first: date, now: datetime) -> list[date]:
        last = dt_util.as_local(now).date()
        return [first + timedelta(days=offset) for offset in range((last - first).days + 1)]

    @staticmethod
    def _rod_day(
        meter: MeterConfig, rod: Mapping[date, MeterDay], day: date, known: DeviceDay | None
    ) -> MeterDay | None:
        """The day of the heating rod; one that is missing stays open, and the day an estimate.

        What is stored of it stays if the recorder has less of the day now.
        """
        if meter.rod_meter is None:
            return None
        new, stored = rod.get(day), known.rod if known is not None else None
        if stored is not None and stored.windows > (new.windows if new is not None else 0):
            return stored
        return new or MeterDay(reasons={NOT_OVER})

    @staticmethod
    def _open(read: _Read, day: date) -> bool:
        """Whether a day may still change: not read when it was over and settled, or not complete."""
        if read.until is None or day_start(day + timedelta(days=1)) + SETTLED_AFTER > read.until:
            return True
        known = read.days.get(day)
        return day not in read.empty and (known is None or NOT_OVER in known.reasons)

    async def _async_days(
        self,
        sensor: str,
        first: date,
        now: datetime,
        log: ChargingLog,
        silent: set[str],
        price: Callable[[datetime], float | None],
    ) -> dict[date, MeterDay]:
        """The days of one sensor from `first` on."""
        recorder = get_instance(self.hass)
        known = await recorder.async_add_executor_job(lambda: get_metadata(self.hass, statistic_ids={sensor}))
        kind = known[sensor][1]["unit_class"] if sensor in known else None
        if kind not in UNITS or (kind == ENERGY and not known[sensor][1]["has_sum"]):
            silent.add(sensor)
            return {}
        begin = day_start(first)
        # A day earlier: the last row before is the start an energy meter is counted from.
        found = await recorder.async_add_executor_job(
            statistics_during_period,
            self.hass,
            begin - timedelta(days=1),
            None,
            {sensor},
            "5minute",
            {kind: UNITS[kind]},
            {"sum"} if kind == ENERGY else {"mean"},
        )
        rows = [
            Row(dt_util.utc_from_timestamp(row["start"]), row.get("sum"), row.get("mean"))
            for row in found.get(sensor, [])
        ]
        if not rows or now - max(row.start for row in rows) > SILENT_AFTER:
            silent.add(sensor)
        windows, reasons = (energy_windows if kind == ENERGY else power_windows)(rows, begin)
        days = meter_days(windows, reasons, log, lambda start: dt_util.as_local(start).date(), price)
        for day, counted in days.items():
            start, end = day_start(day), day_start(day + timedelta(days=1))
            if end <= now and counted.windows < expected_windows(start, end):
                # An energy meter makes up for it when it is back; a power sensor never does.
                last = max(window for window in windows if start <= window < end)
                counted.reasons.add(NOT_OVER if kind == ENERGY and last + WINDOW < end else GAP)
        return days

    def summary(self, identifier: str) -> dict[str, Any] | None:
        """For the diagnostics of a device: counts only, never a value or the name of a sensor."""
        meter = self.meters.get(identifier)
        if meter is None:
            return None
        days = list(self.days(identifier).values())
        log = self.logs.get(identifier)
        reasons: dict[str, int] = {}
        for day in days:
            for reason in day.reasons:
                reasons[reason] = reasons.get(reason, 0) + 1
        return {
            "since": meter.since.isoformat(),
            "meter_of_the_heating_rod": meter.rod_meter is not None,
            "heating_rod_in_the_meter": meter.rod_in_meter,
            "silent": bool({meter.meter, meter.rod_meter} & self.silent),
            "days": len(days),
            "estimated_days": dict(sorted(reasons.items())),
            "charging_log_entries": len(log.entries) if log is not None else 0,
            "readable": self.readable,
        }
