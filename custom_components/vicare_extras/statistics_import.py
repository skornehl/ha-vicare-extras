"""Daily electricity and gas as long-term statistics (opt-in, one option each).

Viessmann keeps the use of the last days in the `day` arrays of
heating.power.consumption.{heating,dhw,total} and heating.gas.consumption.
{heating,dhw,total}. With the option enabled, every closed day is written as
an external statistic (`vicare_extras:<device>_electricity_<circuit>` in kWh,
`vicare_extras:<device>_gas_<circuit>` in m³ or kWh as the API reports it,
sum), so the Energy dashboard has complete days even after Home Assistant was
offline - as long as the day is still in the array (7 closed days).

Each day lands in the (UTC) hour containing local midnight: daily, monthly
and yearly views are right, the hourly view shows the day as one bar.

The whole window is written again when it changes; external statistics are
upserted by start hour, so a day is never counted twice and a day Viessmann
corrects afterwards is updated (while it is still in the array).

Only arrays power_check.py has seen move into the running day are written:
Viessmann sometimes stops moving an array while its timestamp stays current,
and its old values would land on new dates (issue #28, 1.4.0 did that).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from functools import partial
import logging
import re
from time import monotonic as time_monotonic
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    get_metadata,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import ExtrasDevice
from .descriptions import array_unit, prop
from .power_check import ELECTRICITY, OK, Family, period_anchor

_LOGGER = logging.getLogger(__name__)

# An unchanged window is written again after this time (upsert, harmless).
RETRY_SECONDS = 3600

CIRCUITS = (("heating", "heating"), ("dhw", "hot water"), ("total", "total"))
UNIT_CLASSES = {"kWh": "energy", "m³": "volume"}


def statistic_id(identifier: str, circuit: str, family: Family = ELECTRICITY) -> str:
    """External statistic id; only lowercase letters, digits and _."""
    slug = re.sub(r"[^a-z0-9]+", "_", identifier.lower()).strip("_")
    return f"{DOMAIN}:{slug}_{family.name}_{circuit}"


def closed_days(feature: dict[str, Any]) -> list[tuple[date, float]]:
    """(date, value) of the closed days in the array, oldest first.

    Index 0 is the running day (date of the feature timestamp) and is left out.
    """
    anchor = period_anchor(feature)
    values = prop(feature, "day")
    if anchor is None or not isinstance(values, list):
        return []
    days = [
        (date.fromordinal(anchor.toordinal() - i), float(v))
        for i, v in enumerate(values)
        if i >= 1 and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
    ]
    return sorted(days)


def base_sum(stored: list[tuple[date, float, float]], oldest: date) -> float:
    """Running sum just before `oldest`, from stored (day, value, sum) rows.

    Uses the last stored day before the window; without one, the earliest
    stored day inside the window minus its own value; without any, 0.
    """
    before = [row for row in stored if row[0] < oldest]
    if before:
        return max(before)[2]
    if stored:
        first = min(stored)
        return round(first[2] - first[1], 3)
    return 0.0


def cumulative(days: list[tuple[date, float]], base: float) -> list[tuple[date, float, float]]:
    """(date, value, running sum) for all closed days, starting at `base`."""
    rows = []
    total = base
    for day, value in days:
        total = round(total + value, 3)
        rows.append((day, round(value, 3), total))
    return rows


def hour_start(day: date) -> datetime:
    """First full UTC hour at or after local midnight.

    Statistics must start on a full UTC hour. In time zones with a half-hour
    offset rounding down would put the day on 23:30 of the day before, and
    Home Assistant's daily view groups by the local start date.
    """
    midnight = dt_util.as_utc(datetime.combine(day, time(), tzinfo=dt_util.get_default_time_zone()))
    floor = midnight.replace(minute=0, second=0, microsecond=0)
    return floor if floor == midnight else floor + timedelta(hours=1)


def row_day(start: datetime) -> date:
    """Local date a stored row belongs to (inverse of hour_start)."""
    return dt_util.as_local(start).date()


def fill_gaps(
    days: list[tuple[date, float]],
    stored: list[tuple[date, float, float]],
    newest: date | None = None,
) -> list[tuple[date, float]]:
    """Keep the stored value of a day the fetched window lacks.

    Without it, rewriting the sums after a day that came back as None would
    give the next day a zero increment.
    """
    if not days:
        return days
    # `newest` is the last closed day of the window (the day before the
    # anchor), so a missing newest day is kept too and gets its sum rewritten.
    have = {day for day, _ in days}
    oldest = days[0][0]
    newest = max(newest or days[-1][0], days[-1][0])
    extra = [(day, value) for day, value, _ in stored if oldest < day <= newest and day not in have]
    return sorted(days + extra)


def fetch_date(cache_time: datetime | None) -> date | None:
    """Local date of the core fetch.

    PyViCare stores a naive datetime.now() (the system's local time);
    astimezone() reads it as such before converting to HA's time zone.
    """
    if not isinstance(cache_time, datetime):
        return None
    return dt_util.as_local(cache_time.astimezone()).date()


class DailyStatistics:
    """Writes the closed days of all devices, for the given kinds of consumption.

    The whole window of closed days is written again whenever it changes (a
    new day, or Viessmann corrected a day). External statistics are upserted
    by their start hour, so this never duplicates a day; it also repairs days
    an earlier run stored under the wrong date or with a too-low value.
    """

    def __init__(self, hass: HomeAssistant, families: Iterable[Family]) -> None:
        self.hass = hass
        self._families = tuple(families)
        # Statistics already reported as stored in another unit
        self._unit_changed: set[str] = set()
        self._written: dict[str, tuple[tuple[tuple[date, float], ...], float]] = {}
        self._busy = False
        self._pending: dict[str, ExtrasDevice] | None = None
        self._failing = False
        self._warned = False

    async def async_update(self, devices: dict[str, ExtrasDevice]) -> None:
        if self._busy:
            # Keep the newest snapshot for one more pass after the running one,
            # so no update is lost and there is never a second writer.
            self._pending = devices
            return
        if "recorder" not in self.hass.config.components:
            if not self._warned:
                _LOGGER.warning("The recorder is not running, no daily statistics are imported")
                self._warned = True
            return
        self._busy = True
        try:
            next_devices: dict[str, ExtrasDevice] | None = devices
            while next_devices is not None:
                self._pending = None
                await self._async_pass(next_devices)
                next_devices = self._pending
        finally:
            self._busy = False

    async def _async_pass(self, devices: dict[str, ExtrasDevice]) -> None:
        try:
            if not await get_instance(self.hass).async_db_ready:
                return
            # All electricity first: a failing gas import must not stop it.
            for family in self._families:
                for identifier, device in devices.items():
                    for circuit, label in CIRCUITS:
                        feature = device.features.get(f"{family.prefix}{circuit}")
                        if feature is None or not feature.get("isEnabled", True):
                            continue
                        await self._async_write(identifier, device, family, circuit, label, feature)
        except Exception:  # noqa: BLE001 - statistics must never break the entities
            # Once per failure streak, not on every poll.
            if self._failing:
                _LOGGER.debug("Daily statistics still failing", exc_info=True)
            else:
                _LOGGER.exception("Could not import the daily statistics")
            self._failing = True
        else:
            self._failing = False

    async def _async_write(
        self,
        identifier: str,
        device: ExtrasDevice,
        family: Family,
        circuit: str,
        label: str,
        feature: dict[str, Any],
    ) -> None:
        status = device.array_status.get((f"{family.prefix}{circuit}", "day"))
        if status != OK:
            # Frozen, inconsistent, or not yet seen moving into this day.
            if status is not None:
                _LOGGER.debug("Not importing %s %s %s: day array %s", identifier, family.name, circuit, status)
            return
        unit = "kWh" if family is ELECTRICITY else array_unit(feature, "day")
        if unit not in UNIT_CLASSES:
            return
        days = closed_days(feature)
        if not days:
            return
        # Only data of the fetch day: right after midnight, or when the
        # feature has not been updated for a while, the array may already
        # have moved on while its timestamp still names the day before.
        anchor = period_anchor(feature)
        if anchor is None or anchor != fetch_date(device.cache_time):
            return
        sid = statistic_id(identifier, circuit, family)
        window = tuple(days)
        written = self._written.get(sid)
        if written and written[0] == window and time_monotonic() - written[1] < RETRY_SECONDS:
            return  # nothing changed, no database query
        if not await self._async_same_unit(sid, unit):
            return
        stored = await self._async_stored(sid)
        days = fill_gaps(days, stored, anchor - timedelta(days=1))
        base = base_sum(stored, days[0][0])
        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"{device.model} {family.name} {label} (daily, Viessmann)",
            source=DOMAIN,
            statistic_id=sid,
            unit_class=UNIT_CLASSES[unit],
            unit_of_measurement=unit,
        )
        statistics = [
            StatisticData(start=hour_start(day), state=value, sum=total)
            for day, value, total in cumulative(days, base)
        ]
        async_add_external_statistics(self.hass, metadata, statistics)
        # The recorder only queued the write; an unchanged window is written
        # again after RETRY_SECONDS in case the queued job was dropped.
        self._written[sid] = (window, time_monotonic())
        _LOGGER.debug("Wrote %s day(s) into %s", len(statistics), sid)

    async def _async_same_unit(self, sid: str, unit: str) -> bool:
        """Whether the statistic is new or stored in `unit`; m³ and kWh have no common sum."""
        metadata = await get_instance(self.hass).async_add_executor_job(
            partial(get_metadata, self.hass, statistic_ids={sid})
        )
        stored = metadata[sid][1]["unit_of_measurement"] if sid in metadata else unit
        if stored == unit:
            self._unit_changed.discard(sid)
            return True
        if sid not in self._unit_changed:
            self._unit_changed.add(sid)
            _LOGGER.warning(
                "Not importing %s: it is stored in %s, but the device now reports %s. "
                "Delete the statistic to start again in the new unit",
                sid,
                stored,
                unit,
            )
        return False

    async def _async_stored(self, sid: str) -> list[tuple[date, float, float]]:
        """The last 8 stored days (one more than the window) as (day, value, sum)."""
        result = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 8, sid, True, {"state", "sum"}
        )
        stored = []
        for row in result.get(sid) or []:
            start = row["start"]
            start_dt = dt_util.utc_from_timestamp(start) if isinstance(start, (int, float)) else start
            stored.append((row_day(start_dt), float(row.get("state") or 0.0), float(row.get("sum") or 0.0)))
        return stored
