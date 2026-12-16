"""Keeps the gas diary and turns it into cost sensors and cost statistics.

Only started with a gas tariff, or when a diary exists from an earlier one.

Every pass: take the new values from the snapshot, once a day read the days
the recorder knows (our own gas statistic, the "today" sensors of the core
integration), work out all costs again, and write what differs into three
external statistics per device, `vicare_extras:<device>_gas_cost_<part>`.

Nothing else is ever written or cleared: the statistics of the core sensors
and our own gas statistic are only read.

Losing nothing when Home Assistant stops in between:

- What is in the recorder is compared with what was worked out: in the first
  two passes after every start, every hour, and in the pass after a statistic
  was cleared. Whatever is missing or different is written again, so there is
  no "already written" mark that could be wrong.
- Rows can only be taken out by clearing the statistic and writing it again
  (a tariff was deleted or starts later). The diary is on disk before that,
  and both jobs are queued in one step. If the second one is lost, the next
  comparison finds the statistic empty and writes all of it.
- A diary that cannot be read is left alone, and nothing is written.
- If the diary is gone, or older than the recorder, the costs of the days it
  cannot know are taken over into it (Device.kept).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from functools import partial
import logging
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
    get_metadata,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN, VICARE_DOMAIN
from .coordinator import ExtrasDevice, ViCareExtrasConfigEntry
from .gas_costs import (
    CORE_LIST,
    CORE_SUMMARY,
    OWN,
    STEP,
    Measured,
    Periods,
    Quantity,
    Range,
    Tariff,
    daily_costs,
    daily_quantities,
    fill_years,
    summarize,
    used_range,
)
from .gas_diary import HEATING, HOT_WATER, TOTAL, Device, Diary, diary_store
from .power_check import GAS
from .statistics_import import RETRY_SECONDS, UNIT_CLASSES, hour_start, row_day, statistic_id

_LOGGER = logging.getLogger(__name__)

SAVE_DELAY = 300
# If only the running day or month changed. Saved on every stop anyway.
RUNNING_SAVE_DELAY = 3600
# The recorder writes the last hour of a day shortly after midnight.
READ_AFTER = time(0, 15)
# Days read again every day, for hours the recorder added late.
READ_AGAIN = timedelta(days=10)
# Before any statistic of Home Assistant.
BEGINNING = datetime(2000, 1, 1, tzinfo=dt_util.UTC)

# "Today" sensors of the core integration by circuit, the best one first.
CORE_SENSORS = {
    HEATING: (
        (CORE_LIST, "gas_consumption_heating_today"),
        (CORE_SUMMARY, "gas_summary_consumption_heating_currentday"),
    ),
    HOT_WATER: (
        (CORE_LIST, "hotwater_gas_consumption_today"),
        (CORE_SUMMARY, "hotwater_gas_summary_consumption_heating_currentday"),
    ),
    TOTAL: ((CORE_LIST, "gas_consumption_total_today"),),
}

# Parts of the cost statistics, with the end of their name.
COSTS = {
    "heating": "gas cost heating",
    "dhw": "gas cost hot water",
    "total": "gas cost total incl. standing charge",
}

# Steps of the API a day may have on top of what its counter showed.
LATE_STEPS = 10
# Why a day of a core sensor is not used.
BACKWARDS = "backwards"
TOO_HIGH = "too_high"
STUCK = "stuck"

# Start of the hour -> (state, sum)
type Rows = dict[datetime, tuple[float, float]]


def cost_statistic_id(identifier: str, part: str) -> str:
    return statistic_id(identifier, f"cost_{part}", GAS)


def core_days(
    rows: Rows, source: str, step: float, today: date
) -> tuple[dict[date, Measured], dict[date, str]]:
    """Gas of each closed day from the hourly rows of a "today" counter.

    Returns the days and the rejected ones with the reason. On one day the
    counter can neither fall below 0 nor rise by more than the highest value
    it showed: anything else is a jump in the statistic, not gas. A little
    more is fine, the last gas of the day before may be counted after
    midnight. A counter that keeps its value all day did not start again at
    midnight, so it stands still: it says nothing about this day, and the one
    before may have ended too early. A day is complete when the hours around
    both midnights are there; a gap in between does no harm, the counter
    catches up.
    """
    by_day: dict[date, list[datetime]] = {}
    for start in sorted(rows):
        by_day.setdefault(row_day(start), []).append(start)
    hour = timedelta(hours=1)
    days: dict[date, Measured] = {}
    rejected: dict[date, str] = {}
    before = 0.0
    for day, starts in by_day.items():
        end = rows[starts[-1]][1]
        change, before = end - before, end
        if day >= today:
            break
        first, last = hour_start(day), hour_start(day + timedelta(days=1)) - hour
        shown = [rows[start][0] for start in starts]
        if change < -1e-6:
            rejected[day] = BACKWARDS
        elif change > max(shown) + LATE_STEPS * step:
            rejected[day] = TOO_HIGH
        elif change < 1e-6 and min(shown) > 0:
            rejected[day] = STUCK
            if (previous := days.get(day - timedelta(days=1))) is not None:
                days[day - timedelta(days=1)] = replace(previous, complete=False)
        else:
            complete = first - hour in rows and first in rows and last in rows
            days[day] = Measured(round(max(change, 0.0), 3), source, complete)
    return days, rejected


def cost_rows(values: dict[date, float]) -> Rows:
    """Rows of a cost statistic; rounded from the exact sum, so nothing adds up."""
    rows: Rows = {}
    total = 0.0
    for day, value in sorted(values.items()):
        total += value
        rows[hour_start(day)] = (round(value, 4), round(total, 4))
    return rows


class GasTracker:
    """Diary, costs and cost statistics of all gas devices."""

    def __init__(
        self, hass: HomeAssistant, entry: ViCareExtrasConfigEntry, tariffs: list[Tariff], diary: Diary | None
    ) -> None:
        self.hass = hass
        self.tariffs = tariffs
        self.diary = diary or Diary()
        # Costs by device, for the sensors
        self.periods: dict[str, Periods] = {}
        self.today = dt_util.now().date()
        self._store = diary_store(hass, entry.entry_id)
        self._unsaved = False
        self._listeners: list[Callable[[], None]] = []
        # What the costs were worked out from; None: work them out in any case
        self._basis: tuple[dict[str, dict[str, Any]], dict[str, date | None], set[str]] | None = None
        self._quantities: dict[str, dict[str, dict[date, Quantity]]] = {}
        # Rows each cost statistic should have
        self._targets: dict[str, dict[str, Rows]] = {}
        # Devices whose costs in the recorder were compared with the diary
        self._checked: set[str] = set()
        # Statistics compared with the recorder at least once
        self._compared: set[str] = set()
        # Rows known to be in the recorder, and when that was last checked
        self._stored: dict[str, tuple[Rows, float]] = {}
        self._busy = False
        self._pending: dict[str, ExtrasDevice] | None = None
        self._failing = False

    # ------------------------------------------------------------ diary
    async def async_stop(self) -> None:
        """Save the diary; also cancels the delayed save.

        Always, not only with something new: a delayed save may just be
        writing. This one waits for it, so the next tracker, after a reload,
        does not read the file of before.
        """
        if self.diary.devices:
            await self._async_save()

    async def _async_save(self) -> None:
        await self._store.async_save(self.diary.dump())
        self._unsaved = False

    @callback
    def _save_later(self, delay: int = SAVE_DELAY) -> None:
        self._unsaved = True

        def _data() -> dict[str, Any]:
            self._unsaved = False
            return self.diary.dump()

        self._store.async_delay_save(_data, delay)

    def summary(self, identifier: str) -> dict[str, Any] | None:
        """What the diagnostics show: how much is known, never prices or quantities."""
        device = self.diary.devices.get(identifier)
        if device is None:
            return None
        periods = self.periods.get(identifier, Periods())
        return {
            "tariffs": len(self.tariffs),
            "unit": device.unit,
            "recorder_read": device.recorder_read,
            "circuits": {
                name: {
                    "first_day": min(circuit.days, default=None),
                    "last_day": max(circuit.days, default=None),
                    "days_by_source": dict(sorted(Counter(m.source for m in circuit.days.values()).items())),
                    "incomplete_days": sum(not m.complete for m in circuit.days.values()),
                    "rejected_days": dict(sorted(Counter(circuit.rejected.values()).items())),
                    "months": len(circuit.months),
                    "years": len(circuit.years),
                }
                for name, circuit in sorted(device.circuits.items())
            },
            "months_with_estimated_days": sum(p.estimated for p in periods.month.values()),
            "months_with_missing_days": sum(p.missing_days > 0 for p in periods.month.values()),
            "kept_cost_days": len(set().union(*device.kept.values())),
        }

    # --------------------------------------------------------- listeners
    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call `listener` whenever the costs were worked out again."""
        self._listeners.append(listener)
        return partial(self._listeners.remove, listener)

    # ------------------------------------------------------------ update
    async def async_update(self, devices: dict[str, ExtrasDevice]) -> None:
        """Take a snapshot; one that arrives during a pass gets its own pass after it."""
        if self._busy:
            self._pending = devices
            return
        self._busy = True
        try:
            snapshot: dict[str, ExtrasDevice] | None = devices
            while snapshot is not None:
                self._pending = None
                await self._async_pass(snapshot)
                snapshot = self._pending
        finally:
            self._busy = False

    async def _async_pass(self, devices: dict[str, ExtrasDevice]) -> None:
        try:
            now = dt_util.now()
            today = now.date()
            changed = self.diary.close_days(today)
            for snapshot in devices.values():
                changed |= self.diary.read(snapshot, today)
            if changed:
                self._save_later()
            if all(device.recorder_read for device in self.diary.devices.values()):
                # A new diary waits for the recorder, so the costs do not
                # start with a week and jump a moment later.
                self._work_out(today)
            if (
                "recorder" not in self.hass.config.components
                or not await get_instance(self.hass).async_db_ready
            ):
                self._work_out(today)
                return
            await self._async_read_recorder(now)
            self._work_out(today)
            for identifier, device in self.diary.devices.items():
                for part in COSTS:
                    await self._async_write(identifier, device, part)
        except Exception:  # noqa: BLE001 - costs must never break the other entities
            # Once per failure streak, not on every poll.
            _LOGGER.log(
                logging.DEBUG if self._failing else logging.ERROR,
                "Could not update the gas costs",
                exc_info=True,
            )
            self._failing = True
        else:
            self._failing = False

    # ------------------------------------------------------------ costs
    @callback
    def _work_out(self, today: date) -> None:
        """Costs of all devices from the diary, if anything they depend on changed."""
        basis = {
            identifier: {
                name: (
                    dict(circuit.measured(today)),
                    dict(circuit.months),
                    dict(circuit.years),
                    dict(circuit.running_months),
                )
                for name in device.names()
                if (circuit := device.circuits.get(name))
            }
            for identifier, device in self.diary.devices.items()
        }
        seen = {identifier: device.last_seen for identifier, device in self.diary.devices.items()}
        # Circuits without any value are not in the basis, so this says more.
        needs_total = {identifier for identifier, device in self.diary.devices.items() if device.uses_total}
        if today == self.today and (basis, seen, needs_total) == self._basis:
            return
        self.today, self._basis = today, (basis, seen, needs_total)
        if not self._unsaved:
            self._save_later(RUNNING_SAVE_DELAY)
        self._quantities = {
            identifier: {
                name: daily_quantities(days, months, self.diary.devices[identifier].unit, today, running)
                for name, (days, months, _, running) in circuits.items()
            }
            for identifier, circuits in basis.items()
        }
        used = {key: used_range(circuits.values(), seen[key]) for key, circuits in self._quantities.items()}
        for identifier, device in self.diary.devices.items():
            others = [r for key, r in used.items() if key != identifier and r is not None]
            self._work_out_device(identifier, device, others)
        for listener in list(self._listeners):
            listener()

    def _work_out_device(self, identifier: str, device: Device, others: list[Range]) -> None:
        quantities = self._quantities[identifier]
        heating, hot_water = quantities.get(HEATING, {}), quantities.get(HOT_WATER, {})
        # Empty, not None: without a value yet the days are not complete.
        total = quantities.get(TOTAL, {}) if device.uses_total else None
        costs = daily_costs(heating, hot_water, total, device.unit, self.tariffs, others)
        periods = summarize(costs, self.today)
        needed = quantities.keys() | ({TOTAL} if device.uses_total else set())
        years = {name: device.circuit(name).years for name in needed}
        fill_years(periods, quantities, years, device.unit, self.tariffs, self.today, others)
        self.periods[identifier] = periods
        targets = {
            "heating": {day: cost.heating for day, cost in costs.items() if day in heating},
            "dhw": {day: cost.hot_water for day, cost in costs.items() if day in hot_water},
            "total": {day: cost.total for day, cost in costs.items()},
        }
        self._add_kept(device, targets)
        self._targets[identifier] = {part: cost_rows(values) for part, values in targets.items()}

    def _add_kept(self, device: Device, targets: dict[str, dict[date, float]]) -> None:
        """Costs taken over from the recorder, for what cannot be worked out."""
        if not self.tariffs or not device.kept:
            return
        first = self.tariffs[0].valid_from
        used: set[date] = set()
        for part in ("heating", "dhw", "total"):
            for day, cost in device.kept.get(part, {}).items():
                # The total is kept too where only one circuit is known.
                if day >= first and (day not in targets[part] or (part == "total" and day in used)):
                    targets[part][day] = cost
                    used.add(day)

    # --------------------------------------------------------- recorder
    async def _async_rows(
        self, start: datetime, sids: set[str], units: dict[str, str] | None = None
    ) -> dict[str, Rows]:
        """Hourly rows from `start` on by statistic.

        What is still in the recorder's queue counts too: after a quick change
        of two tariffs that may be a clearing the new tracker knows nothing
        of. A job the recorder is just working on can still be missed, so the
        first comparison is repeated in the next pass, see _async_write.
        """
        await get_instance(self.hass).async_block_till_done()
        result = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period, self.hass, start, None, sids, "hour", units, {"state", "sum"}
        )
        out: dict[str, Rows] = {sid: {} for sid in sids}
        for sid, rows in result.items():
            for row in rows:
                state, total = row.get("state"), row.get("sum")
                if state is not None and total is not None:
                    out[sid][dt_util.utc_from_timestamp(row["start"])] = (state, total)
        return out

    async def _async_read_recorder(self, now: datetime) -> None:
        """Days measured before the diary existed, or while the lists could not be used."""
        today = now.date()
        settled = now.time() >= READ_AFTER
        for identifier, device in self.diary.devices.items():
            read = device.recorder_read
            first = identifier not in self._checked
            if read is not None and (read >= today or not (first or settled)):
                continue
            sources = self._sources(identifier, device, own=read is None)
            known = await get_instance(self.hass).async_add_executor_job(
                partial(get_metadata, self.hass, statistic_ids=set(sources))
            )
            # m³ and kWh do not go together; within a class the recorder converts.
            usable = {
                sid
                for sid, (_, meta) in known.items()
                if meta["has_sum"] and meta["unit_class"] == UNIT_CLASSES[device.unit]
            }
            if usable:
                start = BEGINNING if read is None else hour_start(read - READ_AGAIN) - timedelta(hours=1)
                units = {UNIT_CLASSES[device.unit]: device.unit}
                rows = await self._async_rows(start, usable, units)
                for sid, (name, source) in sources.items():
                    if sid in usable:
                        self._take_days(device, name, source, rows[sid], read is not None, today)
            if first:
                await self._async_keep_costs(identifier, device, today)
            self._checked.add(identifier)
            # Shortly after midnight yesterday is read once more.
            device.recorder_read = today if settled else today - timedelta(days=1)
            if read is None:
                # On disk before anything is written, see the module doc.
                await self._async_save()
            else:
                self._save_later()

    def _sources(self, identifier: str, device: Device, own: bool) -> dict[str, tuple[str, str]]:
        """Statistic -> (circuit, source). The registry knows the core sensors by their
        unique ID, whatever their entity ID or language."""
        registry = er.async_get(self.hass)
        out: dict[str, tuple[str, str]] = {}
        for name in device.names():
            if own:
                out[statistic_id(identifier, name, GAS)] = (name, OWN)
            for source, key in CORE_SENSORS[name]:
                entity = registry.async_get_entity_id("sensor", VICARE_DOMAIN, f"{identifier}-{key}")
                if entity is not None:
                    out[entity] = (name, source)
        return out

    @staticmethod
    def _take_days(device: Device, name: str, source: str, rows: Rows, partly: bool, today: date) -> None:
        circuit = device.circuit(name)
        if source == OWN:
            for start, (state, _) in rows.items():
                if (day := row_day(start)) < today:
                    circuit.set_day(day, Measured(round(state, 3), OWN))
            return
        days, rejected = core_days(rows, source, STEP[device.unit], today)
        if partly and rows:
            # The first day read only serves as the start of the next one.
            days.pop(row_day(min(rows)), None)
            rejected.pop(row_day(min(rows)), None)
        for day, value in days.items():
            circuit.set_day(day, value)
        for day, reason in rejected.items():
            if day not in circuit.days or not circuit.days[day].complete:
                circuit.rejected[day] = reason

    async def _async_keep_costs(self, identifier: str, device: Device, today: date) -> None:
        """Take over costs of days this diary cannot know, once after each start.

        These are all days before a new diary, or those since an older one
        was last in use.
        """
        since = device.recorder_read
        sids = {cost_statistic_id(identifier, part): part for part in COSTS}
        start = BEGINNING if since is None else hour_start(since)
        stored = await self._async_rows(start, set(sids))
        if not any(stored.values()):
            return
        self._work_out(today)
        quantities = self._quantities.get(identifier, {})
        known = {name: set(quantities.get(name, {})) for name in (HEATING, HOT_WATER)}
        known["total"] = {day for days in quantities.values() for day in days}
        unknown: set[date] = set()
        for sid, part in sids.items():
            for row, (cost, _) in stored[sid].items():
                day = row_day(row)
                if day < today and (day not in known[part] or (part == "total" and day in unknown)):
                    device.kept.setdefault(part, {})[day] = cost
                    unknown.add(day)
        if not unknown:
            return
        self._basis = None  # work out again, now with them
        _LOGGER.log(
            logging.WARNING if since is None else logging.INFO,
            "The recorder has gas costs of %s day(s) the gas diary knows nothing about. They are "
            "kept as they are and do not follow later tariff changes",
            len(unknown),
        )

    async def _async_write(self, identifier: str, device: Device, part: str) -> None:
        """Make the statistic in the recorder equal to what was worked out."""
        sid = cost_statistic_id(identifier, part)
        target = self._targets[identifier][part]
        rows, checked = self._stored.get(sid, (None, 0.0))
        fresh = rows is not None and time_monotonic() - checked < RETRY_SECONDS
        if fresh and rows is target:
            return  # nothing changed, no database query
        if rows is None or not fresh:
            found = (await self._async_rows(BEGINNING, {sid}))[sid]
            rows = {start: (round(state, 4), round(total, 4)) for start, (state, total) in found.items()}
            checked = time_monotonic()
        target = self._with_latest(target, rows)
        gone = rows.keys() - target.keys()
        changed = {start: row for start, row in target.items() if rows.get(start) != row}
        if gone:
            # Waits for a save that is just being written, too.
            await self._async_save()
        # From here to the end without `await`: nothing can stop between the
        # clearing and the writing.
        if gone:
            get_instance(self.hass).async_clear_statistics([sid])
            changed = target
        if changed:
            metadata = StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=f"{device.model} {COSTS[part]} (daily, Viessmann)",
                source=DOMAIN,
                statistic_id=sid,
                unit_class=None,
                unit_of_measurement=self.hass.config.currency,
            )
            statistics = [
                StatisticData(start=start, state=state, sum=total)
                for start, (state, total) in sorted(changed.items())
            ]
            async_add_external_statistics(self.hass, metadata, statistics)
            _LOGGER.debug("Wrote %s day(s) into %s", len(statistics), sid)
        if gone or sid not in self._compared:
            self._stored.pop(sid, None)  # look again in the next pass
        else:
            self._stored[sid] = (target, checked)
        self._compared.add(sid)

    def _with_latest(self, target: Rows, rows: Rows) -> Rows:
        """Keep the newest stored days while the diary has not caught up with them.

        After a restart today's gas, or yesterday's shortly after midnight, is
        not known until the next fetch. Their rows stay; only their sum
        follows the days before. The same goes for days after today: the
        clock of a small computer can be behind after a power cut.
        """
        if not target:
            return target
        end = max(target)
        newest = row_day(end)
        late = {
            start: state
            for start, (state, _) in rows.items()
            if start > end and row_day(start) > newest and self.today - row_day(start) < READ_AGAIN
        }
        if not late:
            return target
        target, total = dict(target), target[end][1]
        for start, state in sorted(late.items()):
            total = round(total + state, 4)
            target[start] = (state, total)
        return target
