"""Keeps the average price of each day for tariffs that take their price from a sensor.

The recorder keeps the states of a sensor for some days only (10 by default).
The averages are therefore stored (electricity_file.py). Without a tariff that
names a sensor nothing here runs.

The days of today and of yesterday (until shortly after midnight) are read
again at most every five minutes, older ones once: what the recorder still
has of them when a tariff with a sensor is entered.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from itertools import pairwise
import logging
from math import isfinite
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import RecorderRuns, States
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.components.recorder.models import process_timestamp
from homeassistant.components.recorder.util import session_scope
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from sqlalchemy import func

from .costs import Tariff
from .electricity_file import UNREADABLE, ElectricityFile
from .prices import DayPrice, PriceLine, PricePoint, Restart, unit_factor

_LOGGER = logging.getLogger(__name__)

# Between two looks at the recorder
READ_EVERY = timedelta(minutes=5)
# The recorder commits the last states of a day a little after midnight.
SETTLED_AFTER = timedelta(minutes=15)
BEFORE_MIDNIGHT = timedelta(seconds=1)
# Never further back, however long the recorder keeps its states.
READ_BACK = timedelta(days=31)


def price_points(states: list[State], currency: str) -> list[PricePoint]:
    """The states of a price sensor as points; no price where it is no number in the currency."""
    points = []
    for state in states:
        factor = unit_factor(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT), currency)
        try:
            price = float(state.state) * factor if factor is not None else None
        except ValueError:
            price = None
        if price is not None and not isfinite(price):
            price = None
        points.append(PricePoint(state.last_changed, price))
    return points


async def async_price_line(hass: HomeAssistant, sensor: str, start: datetime, end: datetime) -> PriceLine:
    """The price of a sensor from `start` to `end`, from the states the recorder keeps."""
    # From a moment before: the recorder leaves out a state written exactly
    # at the start it is asked for.
    states = await get_instance(hass).async_add_executor_job(
        state_changes_during_period, hass, start - BEFORE_MIDNIGHT, end, sensor
    )
    restarts = await get_instance(hass).async_add_executor_job(_restarts, hass, start, end)
    return PriceLine(price_points(states.get(sensor, []), hass.config.currency), restarts)


def _restarts(hass: HomeAssistant, start: datetime, end: datetime) -> list[Restart]:
    """When Home Assistant started between `start` and `end`, and when it had stopped before.

    From the runs the recorder writes down. A run that did not end properly
    (a crash, a power cut) gets the start of the next one as its end: then the
    last state the recorder wrote before counts, of whatever entity. The first
    run of the database is no restart.
    """
    restarts = []
    with session_scope(hass=hass, read_only=True) as session:
        runs = [
            (process_timestamp(run_start), process_timestamp(run_end), bool(crashed))
            for run_start, run_end, crashed in session.query(
                RecorderRuns.start, RecorderRuns.end, RecorderRuns.closed_incorrect
            )
            .filter(RecorderRuns.start <= end)
            .order_by(RecorderRuns.start.asc())
        ]
        for (_, stopped, crashed), (started, _, _) in pairwise(runs):
            if started is None or started <= start:
                continue
            if crashed or stopped is None or stopped >= started:
                last = (
                    session.query(func.max(States.last_updated_ts))
                    .filter(States.last_updated_ts < started.timestamp())
                    .scalar()
                )
                if last is None:
                    continue
                stopped = dt_util.utc_from_timestamp(last)
            restarts.append(Restart(started, stopped))
    return restarts


def day_start(day: date) -> datetime:
    """Local midnight in UTC; a day has 23 or 25 hours when the clocks change."""
    return dt_util.as_utc(dt_util.start_of_local_day(day))


class PriceBook:
    """The stored averages by sensor and day."""

    def __init__(self, hass: HomeAssistant, file: ElectricityFile, tariffs: list[Tariff]) -> None:
        self.hass = hass
        self._tariffs = tariffs
        self._file = file
        # Sensor -> day -> average
        self.days: dict[str, dict[date, DayPrice]] = {}
        # Sensor -> time up to which the recorder was read
        self._read: dict[str, datetime] = {}
        # Sensor -> closed days the recorder had no price for: not asked for again
        self._empty: dict[str, set[date]] = {}
        # Sensors already reported as gone
        self._warned: set[str] = set()
        # Counts the changes, so the costs know when to be worked out again.
        self.revision = 0
        self._checked: datetime | None = None
        try:
            prices = file.data.get("prices", {}) if file.readable else {}
            self.days = {
                sensor: {date.fromisoformat(day): DayPrice(float(mean), float(share)) for day, (mean, share) in book["days"].items()}
                for sensor, book in prices.items()
            }
            self._read = {sensor: datetime.fromisoformat(book["read"]) for sensor, book in prices.items()}
            self._empty = {
                sensor: {date.fromisoformat(day) for day in book["empty"]} for sensor, book in prices.items()
            }
        except UNREADABLE:
            file.unreadable()
            self.days, self._read, self._empty = {}, {}, {}
        file.keep("prices", self.dump)

    @property
    def readable(self) -> bool:
        return self._file.readable

    @property
    def sensors(self) -> set[str]:
        return {tariff.price_entity for tariff in self._tariffs if tariff.price_entity is not None}

    def dump(self) -> dict[str, Any]:
        return {
            sensor: {
                "read": self._read[sensor].isoformat(),
                "empty": sorted(day.isoformat() for day in self._empty.get(sensor, ())),
                "days": {day.isoformat(): [round(p.mean, 6), round(p.share, 4)] for day, p in sorted(days.items())},
            }
            for sensor, days in sorted(self.days.items())
            if sensor in self._read
        }

    def _needed(self, sensor: str, today: date) -> list[date]:
        """The days a tariff with this sensor applies to, as far back as the recorder may reach."""
        first = today - READ_BACK
        starts = [tariff.valid_from for tariff in self._tariffs]
        days: list[date] = []
        for index, tariff in enumerate(self._tariffs):
            if tariff.price_entity != sensor:
                continue
            last = starts[index + 1] - timedelta(days=1) if index + 1 < len(starts) else today
            day = max(tariff.valid_from, first)
            while day <= min(last, today):
                days.append(day)
                day += timedelta(days=1)
        return days

    async def async_update(self, now: datetime) -> None:
        """Read what is new from the recorder, at most every READ_EVERY."""
        now = dt_util.as_utc(now)
        if not self.readable:
            return
        if self._checked is not None and timedelta() <= now - self._checked < READ_EVERY:
            return
        self._checked = now
        today = dt_util.as_local(now).date()
        oldest = today - min(timedelta(days=get_instance(self.hass).keep_days), READ_BACK)
        for sensor in sorted(self.sensors):
            known = self.days.setdefault(sensor, {})
            read = self._read.get(sensor)
            # Days the recorder cannot reach any more are not remembered as empty.
            empty = self._empty[sensor] = {day for day in self._empty.get(sensor, ()) if day >= oldest}
            # Final: read when the day was over and settled, with a price or without.
            open_days = [
                day
                for day in self._needed(sensor, today)
                if day >= oldest
                and (
                    read is None
                    or day_start(day + timedelta(days=1)) + SETTLED_AFTER > read
                    or (day not in known and day not in empty)
                )
            ]
            if not open_days:
                continue
            self._warn_if_gone(sensor)
            first = min(open_days)
            line = await async_price_line(self.hass, sensor, day_start(first), now)
            changed = False
            for day in open_days:
                price = line.mean(day_start(day), min(day_start(day + timedelta(days=1)), now))
                if price is None:
                    changed |= known.pop(day, None) is not None
                    empty.add(day)
                    continue
                empty.discard(day)
                if known.get(day) != price:
                    known[day] = price
                    changed = True
            self._read[sensor] = now
            self._file.changed(save_soon=changed)
            self.revision += changed

    def _warn_if_gone(self, sensor: str) -> None:
        """A renamed sensor is a new one for the tariff: say so once, the costs fall back silently."""
        if self.hass.states.get(sensor) is not None or er.async_get(self.hass).async_get(sensor) is not None:
            self._warned.discard(sensor)
        elif sensor not in self._warned:
            self._warned.add(sensor)
            _LOGGER.warning(
                "The price sensor %s of an electricity tariff does not exist. Was it renamed? Until "
                "the tariff names an existing sensor, its replacement price counts",
                sensor,
            )

    def summary(self) -> dict[str, Any]:
        """For the diagnostics: counts only, never a price or the name of a sensor."""
        sensors = self.sensors
        return {
            "tariffs": sum(tariff.price_entity is not None for tariff in self._tariffs),
            "sensors": len(sensors),
            "days_with_a_price": sum(len(days) for sensor, days in self.days.items() if sensor in sensors),
            "days_not_all_day": sum(p.share < 0.999 for sensor, days in self.days.items() if sensor in sensors for p in days.values()),
            "readable": self.readable,
        }
