"""Keeps the average price of each day for tariffs that take their price from a sensor.

The recorder keeps the states of a sensor for some days only (10 by default).
The averages are therefore stored, in a file of their own next to the diary:
`.storage/vicare_extras.<entry>.electricity_meter`. It only exists once a
tariff names a sensor; without one nothing here runs.

The days of today and of yesterday (until shortly after midnight) are read
again at most every five minutes, older ones once: what the recorder still
has of them when a tariff with a sensor is entered.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from math import isfinite
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .costs import Tariff
from .prices import DayPrice, PriceLine, PricePoint, unit_factor

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
# Between two looks at the recorder
READ_EVERY = timedelta(minutes=5)
# The recorder commits the last states of a day a little after midnight.
SETTLED_AFTER = timedelta(minutes=15)
SAVE_DELAY = 900
BEFORE_MIDNIGHT = timedelta(seconds=1)
# Never further back, however long the recorder keeps its states.
READ_BACK = timedelta(days=31)


def meter_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}.electricity_meter")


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


def day_start(day: date) -> datetime:
    """Local midnight in UTC; a day has 23 or 25 hours when the clocks change."""
    return dt_util.as_utc(dt_util.start_of_local_day(day))


class PriceBook:
    """The stored averages by sensor and day."""

    def __init__(self, hass: HomeAssistant, entry_id: str, tariffs: list[Tariff]) -> None:
        self.hass = hass
        self._tariffs = tariffs
        self._store = meter_store(hass, entry_id)
        # Sensor -> day -> average
        self.days: dict[str, dict[date, DayPrice]] = {}
        # Sensor -> first day and time up to which the recorder was read
        self._read: dict[str, tuple[date, datetime]] = {}
        # What else the file holds, kept as it is
        self._other: dict[str, Any] = {}
        # False if the file cannot be read: nothing is saved then.
        self.readable = True
        # Counts the changes, so the costs know when to be worked out again.
        self.revision = 0
        self._checked: datetime | None = None
        self._unsaved = False
        self._stopped = False

    @property
    def sensors(self) -> set[str]:
        return {tariff.price_entity for tariff in self._tariffs if tariff.price_entity is not None}

    async def async_load(self) -> None:
        try:
            data = await self._store.async_load()
            if data is None:
                return
            prices = data.get("prices", {})
            self.days = {
                sensor: {date.fromisoformat(day): DayPrice(float(mean), float(share)) for day, (mean, share) in book["days"].items()}
                for sensor, book in prices.items()
            }
            self._read = {
                sensor: (date.fromisoformat(book["from"]), datetime.fromisoformat(book["read"]))
                for sensor, book in prices.items()
            }
            self._other = {key: value for key, value in data.items() if key != "prices"}
        except (HomeAssistantError, NotImplementedError, KeyError, TypeError, ValueError, AttributeError):
            _LOGGER.exception(
                "The stored electricity prices cannot be read. The file is left as it is, "
                "and the replacement prices of the tariffs count"
            )
            self.days, self._read, self.readable = {}, {}, False

    def dump(self) -> dict[str, Any]:
        return {
            **self._other,
            "prices": {
                sensor: {
                    "from": self._read[sensor][0].isoformat(),
                    "read": self._read[sensor][1].isoformat(),
                    "days": {day.isoformat(): [round(p.mean, 6), round(p.share, 4)] for day, p in sorted(days.items())},
                }
                for sensor, days in sorted(self.days.items())
                if sensor in self._read
            },
        }

    def _dump_saved(self) -> dict[str, Any]:
        self._unsaved = False
        return self.dump()

    async def async_stop(self) -> None:
        """Save what is new, which also cancels the delayed save; after it nothing is saved any more."""
        self._stopped = True
        if self._unsaved and self.readable:
            await self._store.async_save(self._dump_saved())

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
        if not self.readable or self._stopped:
            return
        if self._checked is not None and timedelta() <= now - self._checked < READ_EVERY:
            return
        self._checked = now
        today = dt_util.as_local(now).date()
        oldest = today - min(timedelta(days=get_instance(self.hass).keep_days), READ_BACK)
        for sensor in sorted(self.sensors):
            known = self.days.setdefault(sensor, {})
            span = self._read.get(sensor)
            # Final: read when the day was over and settled. Also a day without any price.
            open_days = [
                day
                for day in self._needed(sensor, today)
                if day >= oldest
                and (span is None or day < span[0] or day_start(day + timedelta(days=1)) + SETTLED_AFTER > span[1])
            ]
            if not open_days:
                continue
            first = min(open_days)
            # From a moment before midnight: the recorder leaves out a state
            # written exactly at the start it is asked for.
            states = await get_instance(self.hass).async_add_executor_job(
                state_changes_during_period, self.hass, day_start(first) - BEFORE_MIDNIGHT, now, sensor
            )
            line = PriceLine(price_points(states.get(sensor, []), self.hass.config.currency))
            changed = False
            for day in open_days:
                price = line.mean(day_start(day), min(day_start(day + timedelta(days=1)), now))
                if price is None:
                    changed |= known.pop(day, None) is not None
                elif known.get(day) != price:
                    known[day] = price
                    changed = True
            self._read[sensor] = (min(first, span[0]) if span else first, now)
            self._unsaved = True
            if changed:
                self.revision += 1
                # Not only when Home Assistant stops: after a power cut the recorder
                # may have forgotten the days since the last start.
                self._store.async_delay_save(self._dump_saved, SAVE_DELAY)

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
