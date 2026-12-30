"""Keeps a diary and turns it into cost sensors and cost statistics.

There is one tracker for each kind of energy (cost_kinds.py; <kind> below).
It is only started with a tariff, or when a diary exists from an earlier one.

Every pass: take the new values from the snapshot, once a day read the days
the recorder knows (our own daily statistic, the "today" sensors of the core
integration), work out all costs again, and write what differs into three
external statistics per device, `vicare_extras:<device>_<kind>_cost_<part>`.

With the import of this kind switched on it also writes our daily statistic
(`vicare_extras:<device>_<kind>_<circuit>`) from the diary, today included,
with entered months and whatever else the lists have lost. statistics_import.py
then leaves this kind out, so there is never a second writer.

Nothing else is ever written or cleared: the statistics of other integrations
are only read.

Losing nothing when Home Assistant stops in between:

- What is in the recorder is compared with what was worked out: in the first
  two passes after every start, every hour, and in the pass after a statistic
  was cleared. Whatever is missing or different is written again, so there is
  no "already written" mark that could be wrong.
- Rows can only be taken out by clearing the statistic and writing it again
  (a tariff was deleted or starts later). The diary is on disk before that,
  and both jobs are queued in one step. If the second one is lost, the next
  comparison finds the statistic empty and writes all of it.
- A day our daily statistic has, but the diary does not, is taken into the diary
  (Device.kept) before anything is cleared. Its rows may only disappear for
  months the user took out again (Device.removed).
- A diary that cannot be read is left alone, and nothing is written.
- If the diary is gone, or older than the recorder, the costs of the days it
  cannot know are taken over into it (Device.kept).
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, time, timedelta, tzinfo
from functools import lru_cache, partial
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
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.util import dt as dt_util

from .commands import validation_error
from .const import CONF_SEASON_START, DOMAIN, ISSUE_METER_UNAVAILABLE, VICARE_DOMAIN
from .coordinator import ExtrasDevice, ViCareExtrasConfigEntry
from .cost_kinds import CostKind
from .costs import (
    HEATING,
    HOT_WATER,
    KWH,
    OWN,
    TOTAL,
    Bill,
    BillCheck,
    DayUse,
    Measured,
    Metered,
    Periods,
    Quantity,
    Range,
    Tariff,
    check_bill,
    check_month,
    daily_costs,
    daily_quantities,
    daily_use,
    fill_years,
    month_label,
    summarize,
    tariff_on,
    used_range,
    year_length,
)
from .diary import Device, Diary, diary_store
from .electricity_file import ElectricityFile
from .meter_book import MeterBook, price_mark
from .power_check import is_number
from .price_book import PriceBook
from .statistics_import import (
    CIRCUITS,
    RETRY_SECONDS,
    UNIT_CLASSES,
    async_same_unit,
    hour_start,
    row_day,
    statistic_id,
)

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

# Parts of the cost statistics, see CostTracker._cost_labels
COSTS = ("heating", "dhw", "total")

# Steps of the API a day may have on top of what its counter showed.
LATE_STEPS = 10
CIRCUIT_NAMES = (HEATING, HOT_WATER, TOTAL)
# Circuits in the answers of the actions
ANSWER_NAMES = {HEATING: "heating", HOT_WATER: "hot_water"}
# Why a day of a core sensor is not used.
BACKWARDS = "backwards"
TOO_HIGH = "too_high"
STUCK = "stuck"

# Start of the hour -> (state, sum)
type Rows = dict[datetime, tuple[float, float]]


def core_days(
    rows: Rows, source: str, step: float, today: date
) -> tuple[dict[date, Measured], dict[date, str]]:
    """Quantity of each closed day from the hourly rows of a "today" counter.

    Returns the days and the rejected ones with the reason. On one day the
    counter can neither fall below 0 nor rise by more than the highest value
    it showed: anything else is a jump in the statistic, not real. A little
    more is fine, the last of the day before may be counted after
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


@lru_cache(maxsize=10_000)
def _row_start(day: date, _zone: tzinfo) -> datetime:
    """hour_start, remembered: every value of today works out all rows again."""
    return hour_start(day)


def stored_day(start: datetime) -> date:
    """Day a row of one of our statistics stands for.

    The day at noon of it, not at its start: after the time zone was moved to
    the west the old rows start on the evening before.
    """
    return row_day(start + timedelta(hours=12))


def statistic_rows(values: dict[date, float]) -> Rows:
    """Rows of a statistic; rounded from the exact sum, so nothing adds up."""
    rows: Rows = {}
    total = 0.0
    zone = dt_util.get_default_time_zone()
    for day, value in sorted(values.items()):
        total += value
        rows[_row_start(day, zone)] = (round(value, 4), round(total, 4))
    return rows


class TrackerStopped(Exception):
    """The entry was reloaded meanwhile; another tracker has the diary now."""


class CostTracker:
    """Diary, costs and statistics of one kind of energy on all devices."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ViCareExtrasConfigEntry,
        kind: CostKind,
        tariffs: list[Tariff],
        diary: Diary | None,
        readable: bool = True,
        preview: bool = False,
        file: ElectricityFile | None = None,
        prices: PriceBook | None = None,
        meters: MeterBook | None = None,
    ) -> None:
        self.hass = hass
        self.kind = kind
        self.tariffs = tariffs
        # The same with the factor of today, see _work_out_factors
        self.current_tariffs = tariffs
        self.diary = diary or Diary(kind)
        # False if there is a diary that cannot be read: nothing may run then.
        self.readable = readable
        # Only collects, to answer a check without a diary; saves nothing.
        self._preview = preview
        # Averages of the days for tariffs with a price from a sensor; None without such a tariff
        self.prices = prices
        # Where they are stored
        self._file = file
        self._price_revision = 0
        # What the meters of the devices counted; None without a meter
        self.meters = meters
        self._meter_revision = 0
        # Device -> metered day -> the heating rod and the costs per five minutes
        self._metered: dict[str, dict[date, Metered]] = {}
        self._entry_id = entry.entry_id
        # Month the heating season starts with; None: no costs per season
        self.season_start: int | None = entry.options.get(CONF_SEASON_START)
        # After a reload another tracker has the diary: this one must not save.
        self._stopped = False
        # Whether our daily statistic is written too, and its parts: name as in
        # statistics_import.py, circuit. The parts are also keys of Device.kept.
        self._writes_daily = kind.import_option is not None and bool(entry.options.get(kind.import_option))
        self._daily_parts = {
            f"{kind.name}_{circuit}": (f"{kind.name} {label}", circuit) for circuit, label in CIRCUITS
        }
        # Parts of the cost statistics with the end of their name
        self._cost_labels = {
            "heating": f"{kind.name} cost heating",
            "dhw": f"{kind.name} cost hot water",
            "total": f"{kind.name} cost {kind.total_label}",
        }
        # Costs by device, for the sensors
        self.periods: dict[str, Periods] = {}
        self.today = dt_util.now().date()
        self._store = diary_store(hass, entry.entry_id, kind)
        self._unsaved = False
        self._listeners: list[Callable[[], None]] = []
        # What the costs were worked out from; None: work them out in any case
        self._basis: (
            tuple[dict[str, dict[str, Any]], dict[str, date | None], set[str], dict[str, frozenset[str]]] | None
        ) = None
        self._quantities: dict[str, dict[str, dict[date, Quantity]]] = {}
        # For check_bill, from the same quantities; None: not worked out yet
        self._billable: list[tuple[dict[date, DayUse], Range | None, str]] | None = None
        # What each day of a statistic should have, and its rows
        self._values: dict[str, dict[str, dict[date, float]]] = {}
        self._targets: dict[str, dict[str, Rows]] = {}
        # Statistics the recorder has without any row that should go
        self._tidy: set[str] = set()
        # Daily statistics already reported as stored in another unit
        self._unit_changed: set[str] = set()
        # Devices whose costs in the recorder were compared with the diary
        self._checked: set[str] = set()
        # Statistics compared with the recorder at least once
        self._compared: set[str] = set()
        # Rows known to be in the recorder, and when that was last checked
        self._stored: dict[str, tuple[Rows, float]] = {}
        self._busy = False
        self._pending: dict[str, ExtrasDevice] | None = None
        self._failing = False
        # Passes and actions change the diary one after the other.
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ diary
    async def async_stop(self) -> None:
        """Save the diary; also cancels the delayed save.

        Always, not only with something new: a delayed save may just be
        writing. This one waits for it, so the next tracker, after a reload,
        does not read the file of before.
        """
        self._stopped = True
        if self._file is not None:
            await self._file.async_stop()
        if self.diary.devices:
            await self._store.async_save(self.diary.dump())

    async def _async_save(self) -> None:
        if self._stopped:
            raise TrackerStopped
        await self._store.async_save(self.diary.dump())
        self._unsaved = False

    @callback
    def _save_later(self, delay: int = SAVE_DELAY) -> None:
        if self._preview or self._stopped:
            return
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
        circuits: dict[str, dict[str, Any]] = {
            name: {
                "first_day": min(circuit.days, default=None),
                "last_day": max(circuit.days, default=None),
                "days_by_source": dict(sorted(Counter(m.source for m in circuit.days.values()).items())),
                "incomplete_days": sum(not m.complete for m in circuit.days.values()),
                "rejected_days": dict(sorted(Counter(circuit.rejected.values()).items())),
                "months": len(circuit.months),
                "years": len(circuit.years),
                "imported_months": len(circuit.imported),
            }
            for name, circuit in sorted(device.circuits.items())
        }
        out: dict[str, Any] = {
            "tariffs": len(self.tariffs),
            "tariffs_with_a_bill": sum(tariff.bill is not None for tariff in self.tariffs),
            "bills_without_a_factor": sum(
                tariff.bill is not None and self.check_bill(tariff.bill).factor is None for tariff in self.tariffs
            ),
            "unit": device.unit,
            "recorder_read": device.recorder_read,
            "circuits": circuits,
            "months_with_estimated_days": sum(p.estimated for p in periods.month.values()),
            "months_with_missing_days": sum(p.missing_days > 0 for p in periods.month.values()),
            f"writes_{self.kind.name}_statistic": self._writes_daily,
            "kept_cost_days": len(set().union(*(days for part, days in device.kept.items() if part in COSTS))),
            f"kept_{self.kind.name}_days": len(
                set().union(*(days for part, days in device.kept.items() if part in self._daily_parts))
            ),
        }
        if self.prices is not None:
            out["price_sensors"] = self.prices.summary()
        if self.meters is not None:
            out["meter"] = self.meters.summary(identifier)
        if not self.kind.careful:
            return out
        # Electricity: no bills and no entered months, and its daily statistic is
        # written by the import of 1.4, not here.
        for key in ("tariffs_with_a_bill", "bills_without_a_factor", f"writes_{self.kind.name}_statistic"):
            del out[key]
        for name, shown in circuits.items():
            del shown["imported_months"]
            circuit = device.circuits[name]
            shown |= {
                # Only of a circuit that has a value today
                "today_doubtful": (circuit.doubtful or circuit.unchecked == self.today) and circuit.running_day is not None,
                "doubted_days": len(circuit.doubted),
                "unsure_months": len(circuit.unsure),
            }
        days, months = device.contradictions()
        return out | {
            "uses_total": device.uses_total,
            "total_for_good": device.total_for_good,
            "contradicting_days": len(days),
            "contradicting_months": len(months),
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
            async with self._lock:
                if await self._async_collect(devices):
                    await self._async_write_all()
        except TrackerStopped:
            return
        except Exception:  # noqa: BLE001 - costs must never break the other entities
            # Once per failure streak, not on every poll.
            _LOGGER.log(
                logging.DEBUG if self._failing else logging.ERROR,
                "Could not update the %s costs",
                self.kind.name,
                exc_info=True,
            )
            self._failing = True
        else:
            self._failing = False

    async def _async_collect(self, devices: dict[str, ExtrasDevice]) -> bool:
        """Bring the diary and the costs up to date; whether there is a recorder to write to."""
        now = dt_util.now()
        today = now.date()
        changed = self.diary.close_days(today)
        for snapshot in devices.values():
            changed |= self.diary.read(snapshot, today)
        if self.meters is not None:
            for identifier in self.meters.meters:
                metered = devices.get(identifier)
                if identifier not in self.diary.devices and metered is not None and metered.features:
                    # It reports no electricity itself, like an older heat pump:
                    # its costs are what the meter counted, from its first day on.
                    self.diary.devices[identifier] = Device(metered.model, KWH)
                    changed = True
        if changed:
            self._save_later()
        if self.meters is not None:
            self.meters.note(now, devices)
        new = not all(device.recorder_read for device in self.diary.devices.values())
        if not new:
            # A new diary waits for the recorder, so the costs do not start
            # with a week and jump a moment later.
            self._work_out(today)
        recorder = "recorder" in self.hass.config.components and await get_instance(self.hass).async_db_ready
        if recorder:
            if self.prices is not None:
                await self.prices.async_update(now)
                if self._stopped:
                    raise TrackerStopped
            if self.meters is not None:
                await self.meters.async_update(now)
                if self._stopped:
                    raise TrackerStopped
                self._report_silent_meters()
            await self._async_read_recorder(now)
            if new and not self._preview:
                # On disk before anything is written, see the module doc.
                await self._async_save()
        self._work_out(today)
        return recorder

    async def _async_write_all(self) -> None:
        for identifier, device in self.diary.devices.items():
            for part in COSTS:
                await self._async_write(identifier, device, part)
            if not self._writes_daily:
                continue
            for part in self._daily_parts:
                await self._async_write(identifier, device, part)
            if device.removed and self._tidy.issuperset(self._sid(identifier, p) for p in self._daily_parts):
                device.removed.clear()
                self._save_later()

    async def async_check_bill(self, devices: dict[str, ExtrasDevice], bill: Bill) -> BillCheck:
        """The quantity of a billing period, for the form."""
        async with self._lock:
            await self._async_collect(devices)
            if self._stopped:
                # Reloaded while it waited: another tracker has the diary now.
                raise TrackerStopped
            return self.check_bill(bill)

    # ------------------------------------------------------------ entered months
    async def async_import_months(
        self,
        devices: dict[str, ExtrasDevice],
        identifier: str,
        months: dict[str, dict[str, float]],
        dry_run: bool,
    ) -> dict[str, Any] | None:
        """Check months ({month: {circuit: value}}) against the diary and, unless `dry_run`, enter them.

        Returns the answer of the action, None if nothing is known of the device.
        The caller reloads the entry afterwards; the statistics are written then.
        Raises TrackerStopped, before anything is entered, if the entry was
        reloaded while this waited.
        """
        async with self._lock:
            await self._async_collect(devices)
            if self._stopped:
                raise TrackerStopped
            device = self.diary.devices.get(identifier)
            if device is None:
                return None
            if device.other_unit:
                # The user enters what the device shows now, the diary has the old unit.
                raise validation_error("gas_unit_changed", unit=device.unit)
            answer = self._check_months(device, months)
            if not dry_run:
                for label, values in months.items():
                    for name, value in values.items():
                        device.import_month(name, label, value)
                await self._async_save()
            return answer

    async def async_remove_months(
        self, identifier: str, first: str | None, last: str | None
    ) -> dict[str, dict[str, float]]:
        """Take entered months out again, like async_import_months."""
        async with self._lock:
            if self._stopped:
                raise TrackerStopped
            device = self.diary.devices.get(identifier)
            removed = device.remove_months(first, last) if device is not None else {}
            if removed:
                await self._async_save()
            return removed

    async def async_change_months(
        self,
        devices: dict[str, ExtrasDevice],
        identifier: str,
        entered: dict[str, dict[str, float]],
        removed: dict[str, set[str]],
    ) -> bool | None:
        """Enter months and take others out in one step, for the settings page.

        The same rules as async_import_months. `removed` holds {month: circuits}.
        Whether anything changed, None if nothing is known of the device; the
        caller reloads the entry then, as after the actions.
        """
        async with self._lock:
            await self._async_collect(devices)
            if self._stopped:
                raise TrackerStopped
            device = self.diary.devices.get(identifier)
            if device is None:
                return None
            if device.other_unit:
                raise validation_error("gas_unit_changed", unit=device.unit)
            before = {name: dict(circuit.imported) for name, circuit in device.circuits.items()}
            for label, names in removed.items():
                for name in names:
                    device.remove_month(name, label)
            for label, values in entered.items():
                for name, value in values.items():
                    device.import_month(name, label, value)
            if before == {name: circuit.imported for name, circuit in device.circuits.items()}:
                return False
            await self._async_save()
            return True

    @property
    def ready(self) -> bool:
        """Whether the costs were worked out since the start."""
        return self._basis is not None

    def quantities(self, identifier: str) -> dict[str, dict[date, Quantity]]:
        """What counts on each day by circuit, as the costs use it."""
        return self._quantities.get(identifier, {})

    def _check_months(self, device: Device, months: dict[str, dict[str, float]]) -> dict[str, Any]:
        """How every entered month is used, and the closed years with them."""
        answer: dict[str, Any] = {"unit": device.unit, f"writes_{self.kind.name}_statistic": self._writes_daily}
        viessmann, step = device.closed_months(months), self.kind.steps[device.unit]
        checked: list[dict[str, Any]] = [
            {
                "month": label,
                **{
                    ANSWER_NAMES[name]: check_month(
                        device.circuit(name).days, label, value, viessmann.get(name, {}).get(label), step
                    )
                    for name, value in sorted(months[label].items(), reverse=True)
                },
            }
            for label in sorted(months)
        ]
        answer["differences"] = [
            {"month": month["month"], "circuit": name, **month[name]}
            for month in checked
            for name in ANSWER_NAMES.values()
            if name in month and month[name]["differs"]
        ]
        years = []
        for year in sorted({label[:4] for label in months}):
            if int(year) >= self.today.year:
                continue
            entry: dict[str, Any] = {"year": year}
            for name, shown in ANSWER_NAMES.items():
                circuit = device.circuit(name)
                entered = {label: values[name] for label, values in months.items() if name in values}
                days = daily_quantities(
                    circuit.measured(self.today),
                    viessmann.get(name, {}),
                    step,
                    self.today,
                    circuit.running_months,
                    circuit.imported | entered,
                )
                of_year = [q.value for day, q in days.items() if day.year == int(year)]
                total, known = round(sum(of_year), 3), circuit.years.get(year)
                entry[shown] = {
                    "total": total,
                    "missing_days": year_length(int(year)) - len(of_year),
                    "viessmann": known,
                    "difference": None if known is None else round(total - known, 3),
                }
            years.append(entry)
        return answer | {"years": years, "months": checked}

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
                    dict(circuit.imported),
                    frozenset(circuit.unsure),
                )
                for name in CIRCUIT_NAMES
                if (circuit := device.circuits.get(name))
            }
            for identifier, device in self.diary.devices.items()
        }
        seen = {identifier: device.last_seen for identifier, device in self.diary.devices.items()}
        # Circuits without any value are not in the basis, so this says more.
        needs_total = {identifier for identifier, device in self.diary.devices.items() if device.uses_total}
        # Which circuits must have a value, for the days and the years
        reported = {identifier: frozenset(device.reported) for identifier, device in self.diary.devices.items()}
        price_revision = self.prices.revision if self.prices is not None else 0
        meter_revision = self.meters.revision if self.meters is not None else 0
        if (
            today == self.today
            and (basis, seen, needs_total, reported) == self._basis
            and (price_revision, meter_revision) == (self._price_revision, self._meter_revision)
        ):
            return
        self.today, self._basis = today, (basis, seen, needs_total, reported)
        self._price_revision, self._meter_revision = price_revision, meter_revision
        if not self._unsaved:
            self._save_later(RUNNING_SAVE_DELAY)
        self._quantities = {}
        for identifier, device in self.diary.devices.items():
            months, step = device.closed_months(), self.kind.steps[device.unit]
            self._quantities[identifier] = {
                name: daily_quantities(days, months[name], step, today, running, imported, self.kind.careful, unsure)
                for name, (days, _, _, running, imported, unsure) in basis[identifier].items()
            }
            if self.kind.careful:
                device.mark_contradictions(self._quantities[identifier])
            self._metered[identifier] = self._take_meter(identifier, device, self._quantities[identifier])
        used = {key: used_range(circuits.values(), seen[key]) for key, circuits in self._quantities.items()}
        self._billable = None
        self._work_out_factors()
        for identifier, device in self.diary.devices.items():
            others = [r for key, r in used.items() if key != identifier and r is not None]
            self._work_out_device(identifier, device, others)
        for listener in list(self._listeners):
            listener()

    def _take_meter(
        self, identifier: str, device: Device, quantities: dict[str, dict[date, Quantity]]
    ) -> dict[date, Metered]:
        """Put what the meter of a device counted in the place of Viessmann's values.

        Returns the metered days. The kWh of a heating rod that has a meter of
        its own are in heating and hot water. A day priced with the sensor of
        its tariff has its costs per five minutes. What the meter could not
        tell apart is split like Viessmann's values of that day, all heating
        without them. From the first day of the meter on, a day it has nothing
        of keeps Viessmann's values as an estimate.
        """
        meter = self.meters.meters.get(identifier) if self.meters is not None else None
        if meter is None or self.meters is None:
            return {}
        days = self.meters.counted(identifier)
        heating, hot_water = quantities.setdefault(HEATING, {}), quantities.setdefault(HOT_WATER, {})
        total = quantities.setdefault(TOTAL, {}) if device.uses_total else quantities.get(TOTAL, {})
        rods: dict[date, Metered] = {}
        for name in CIRCUIT_NAMES:
            circuit = quantities.get(name, {})
            for day, quantity in circuit.items():
                if day >= meter.since and day not in days and not quantity.estimated:
                    circuit[day] = Quantity(quantity.value, estimated=True)
        for day, counted in days.items():
            known = (heating.get(day), hot_water.get(day))
            both = sum(quantity.value for quantity in known if quantity is not None)
            share = known[0].value / both if known[0] is not None and known[1] is not None and both > 0 else None
            for_heating, for_hot_water = counted.meter.split(share)
            costs = counted.meter.split_cost(share)
            rod_kwh = 0.0
            rod_costs: tuple[float, float] | None = (0.0, 0.0)
            if counted.rod is not None:
                rod, rod_costs = counted.rod.split(share), counted.rod.split_cost(share)
                for_heating, for_hot_water, rod_kwh = for_heating + rod[0], for_hot_water + rod[1], sum(rod)
            tariff = tariff_on(self.tariffs, day)
            by_window = (
                costs is not None
                and rod_costs is not None
                and price_mark(tariff) is not None
                and counted.priced_by == price_mark(tariff)
            )
            rods[day] = Metered(
                rod_kwh,
                (costs[0] + rod_costs[0], costs[1] + rod_costs[1], sum(rod_costs))
                if by_window and costs is not None and rod_costs is not None
                else None,
            )
            estimated = bool(counted.reasons)
            heating[day] = Quantity(for_heating, estimated)
            hot_water[day] = Quantity(for_hot_water, estimated)
            if device.uses_total or day in total:
                total[day] = Quantity(for_heating + for_hot_water, estimated)
        return rods

    def _report_silent_meters(self) -> None:
        """A repair while a meter has no values; the days fall back to Viessmann's."""
        assert self.meters is not None
        issue = f"{ISSUE_METER_UNAVAILABLE}_{self._entry_id}"
        if not self.meters.silent:
            ir.async_delete_issue(self.hass, DOMAIN, issue)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_METER_UNAVAILABLE,
            translation_placeholders={"sensors": ", ".join(sorted(self.meters.silent))},
        )

    def check_bill(self, bill: Bill) -> BillCheck:
        """The quantity of a billing period, from the same quantities as the costs."""
        if self._billable is None:
            self._billable = [
                self._billable_use(device, self._quantities.get(identifier, {}))
                for identifier, device in self.diary.devices.items()
            ]
        return check_bill(bill, self._billable)

    def _billable_use(
        self, device: Device, quantities: dict[str, dict[date, Quantity]]
    ) -> tuple[dict[date, DayUse], Range | None, str]:
        """Quantity of each day that is really known, the days the device was in use, and its unit."""
        use = daily_use(
            quantities.get(HEATING, {}),
            quantities.get(HOT_WATER, {}),
            quantities.get(TOTAL, {}) if device.uses_total else None,
            {name for name in (HEATING, HOT_WATER) if not device.circuit(name).own},
            strict=True,
        )
        known = device.known_days(use)
        # A device that is gone was in use until its last day with any.
        seen = self.today if device.last_seen == self.today else None
        return {day: use[day] for day in known}, used_range(quantities.values(), seen), device.unit

    def factor(self, check: BillCheck) -> float | None:
        """The factor that applies to a bill: the one worked out, or the last one it had.

        Days estimated from the running month change with every poll: then the
        first factor stays until the month is over.
        """
        last = self.diary.factors.get(check.bill.key)
        if last is not None and (check.factor is None or check.estimated_until >= month_label(self.today)):
            return last
        return check.factor

    def _work_out_factors(self) -> None:
        """The factor of every tariff with a bill; without any the one it was saved with."""
        self.current_tariffs = []
        for tariff in self.tariffs:
            if (bill := tariff.bill) is not None and (factor := self.factor(self.check_bill(bill))) is not None:
                if factor != self.diary.factors.get(bill.key):
                    self.diary.factors[bill.key] = factor
                    if not self._unsaved:
                        self._save_later()
                tariff = replace(tariff, factor=factor)
            self.current_tariffs.append(tariff)

    def _work_out_device(self, identifier: str, device: Device, others: list[Range]) -> None:
        quantities = self._quantities[identifier]
        heating, hot_water = quantities.get(HEATING, {}), quantities.get(HOT_WATER, {})
        # Empty, not None: without a value yet the days are not complete.
        total = quantities.get(TOTAL, {}) if device.uses_total else None
        # What the device itself reports; the user may have entered more.
        own = {name for name, circuit in device.circuits.items() if circuit.own}
        entered_only = {HEATING, HOT_WATER} - own - device.reported
        costs = daily_costs(
            heating,
            hot_water,
            total,
            device.unit,
            self.current_tariffs,
            others,
            entered_only,
            strict=self.kind.careful,
            prices=self.prices.days if self.prices is not None else None,
            metered=self._metered.get(identifier) if self.meters is not None else None,
        )
        periods = summarize(costs, self.today, self.season_start)
        counted = {name: days for name, days in quantities.items() if name != TOTAL or device.uses_total}
        needed = (counted.keys() & own) | ({TOTAL} if device.uses_total else device.reported)
        years = {name: device.circuit(name).years for name in needed}
        fill_years(periods, counted, years, device.unit, self.current_tariffs, self.today, others)
        self.periods[identifier] = periods
        values = {
            "heating": {day: cost.heating for day, cost in costs.items() if day in heating},
            "dhw": {day: cost.hot_water for day, cost in costs.items() if day in hot_water},
            "total": {day: cost.total for day, cost in costs.items()},
        }
        if self.meters is not None and identifier in self.meters.meters and not any(device.circuits.values()):
            # Only the meter knows these days. Without it (removed, moved to another
            # device, its file lost) nothing could work them out again, and their
            # rows would be cleared: the diary keeps what they cost. Not the running
            # day: a meter that falls silent may not stand for it in the end.
            for part in COSTS:
                closed = {day: cost for day, cost in values[part].items() if day < self.today}
                if closed:
                    device.kept.setdefault(part, {}).update(closed)
        self._add_kept(device, values)
        if self._writes_daily:
            for part, (_, name) in self._daily_parts.items():
                days = (
                    self._daily_total(device, quantities, own)
                    if name == TOTAL
                    else {day: quantity.value for day, quantity in quantities.get(name, {}).items()}
                )
                values[part] = {**device.kept.get(part, {}), **days}
        self._values[identifier] = values
        self._targets[identifier] = {part: statistic_rows(days) for part, days in values.items()}

    @staticmethod
    def _daily_total(
        device: Device, quantities: dict[str, dict[date, Quantity]], own: set[str]
    ) -> dict[date, float]:
        """All that was used on each day, for our daily statistic.

        Heating + hot water, if no circuit the device reports is missing. The
        total it reports counts instead where one of them is only an estimate
        or missing, and always on a device where it is more. There, entered
        months have no total: they are heating + hot water again.
        """
        total = quantities.get(TOTAL, {})
        parts = {name: quantities[name] for name in (HEATING, HOT_WATER) if name in quantities}
        entered = device.entered_months()
        out: dict[date, float] = {}
        for day in {day for days in (total, *parts.values()) for day in days}:
            known = [days[day] for days in parts.values() if day in days]
            complete = bool(known) and all(day in days for name, days in parts.items() if name in own)
            whole = total.get(day)
            if device.uses_total:
                add_up = whole is None and complete and month_label(day) in entered
            else:
                exact = not any(quantity.estimated for quantity in known)
                add_up = complete and (whole is None or whole.estimated or exact)
            if add_up:
                out[day] = sum(quantity.value for quantity in known)
            elif whole is not None:
                out[day] = whole.value
        return out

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
            self._save_later()

    def _sid(self, identifier: str, part: str) -> str:
        """Statistic ID of a part of the costs or of our daily statistic."""
        name = self._daily_parts[part][1] if part in self._daily_parts else f"cost_{part}"
        return statistic_id(identifier, name, self.kind.family)

    def _sources(self, identifier: str, device: Device, own: bool) -> dict[str, tuple[str, str]]:
        """Statistic -> (circuit, source). The registry knows the core sensors by their
        unique ID, whatever their entity ID or language."""
        registry = er.async_get(self.hass)
        out: dict[str, tuple[str, str]] = {}
        for name in CIRCUIT_NAMES:
            if own:
                out[statistic_id(identifier, name, self.kind.family)] = (name, OWN)
            for source, key in self.kind.core_sensors[name]:
                entity = registry.async_get_entity_id("sensor", VICARE_DOMAIN, f"{identifier}-{key}")
                if entity is not None:
                    out[entity] = (name, source)
        return out

    def _take_days(
        self, device: Device, name: str, source: str, rows: Rows, partly: bool, today: date
    ) -> None:
        circuit = device.circuit(name)
        if source == OWN:
            # Read from the first row on: its sum starts at 0.
            before = 0.0
            for start, (state, total) in sorted(rows.items()):
                if self.kind.careful:
                    # 1.4.0 could store wrong days, and the changelog says to repair them with
                    # "Adjust sum". That changes the sum only, not the value of the day.
                    state = max(total - before, 0.0)
                before = total
                if (day := stored_day(start)) < today and is_number(state):
                    circuit.set_day(day, Measured(round(state, 4), OWN))
            return
        days, rejected = core_days(rows, source, self.kind.steps[device.unit], today)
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
        sids = {self._sid(identifier, part): part for part in COSTS}
        start = BEGINNING if since is None else hour_start(since)
        stored = await self._async_rows(start, set(sids))
        if not any(stored.values()):
            return
        self._work_out(today)
        quantities = self._quantities.get(identifier, {})
        known = {name: set(quantities.get(name, {})) for name in (HEATING, HOT_WATER)}
        known["total"] = known[HEATING] | known[HOT_WATER]
        if device.uses_total:
            known["total"] |= quantities.get(TOTAL, {}).keys()
        unknown: set[date] = set()
        for sid, part in sids.items():
            for row, (cost, _) in stored[sid].items():
                day = stored_day(row)
                if not is_number(cost):
                    continue
                if day < today and (day not in known[part] or (part == "total" and day in unknown)):
                    device.kept.setdefault(part, {})[day] = cost
                    unknown.add(day)
        if not unknown:
            return
        self._basis = None  # work out again, now with them
        _LOGGER.log(
            logging.WARNING if since is None else logging.INFO,
            "The recorder has %s costs of %s day(s) the %s diary knows nothing about. They are "
            "kept as they are and do not follow later tariff changes",
            self.kind.name,
            len(unknown),
            self.kind.name,
        )

    async def _async_write(self, identifier: str, device: Device, part: str) -> None:
        """Make the statistic in the recorder equal to what was worked out."""
        sid = self._sid(identifier, part)
        target = self._targets[identifier][part]
        rows, checked = self._stored.get(sid, (None, 0.0))
        fresh = rows is not None and time_monotonic() - checked < RETRY_SECONDS
        if fresh and rows is target:
            return  # nothing changed, no database query
        daily = part in self._daily_parts
        if rows is None or not fresh:
            if daily and not await async_same_unit(self.hass, sid, device.unit, self._unit_changed):
                return
            found = (await self._async_rows(BEGINNING, {sid}))[sid]
            rows = {start: (round(state, 4), round(total, 4)) for start, (state, total) in found.items()}
            checked = time_monotonic()
        target = self._with_unknown(identifier, device, part, rows) if daily else self._with_latest(target, rows)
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
            label = self._daily_parts[part][0] if daily else self._cost_labels[part]
            metered = self.meters is not None and identifier in self.meters.meters
            metadata = StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                # With a meter of the device the quantities are the meter's from its first day on.
                name=f"{device.model} {label} (daily, {'meter' if metered else 'Viessmann'})",
                source=DOMAIN,
                statistic_id=sid,
                unit_class=UNIT_CLASSES[device.unit] if daily else None,
                unit_of_measurement=device.unit if daily else self.hass.config.currency,
            )
            statistics = [
                StatisticData(start=start, state=state, sum=total)
                for start, (state, total) in sorted(changed.items())
            ]
            async_add_external_statistics(self.hass, metadata, statistics)
            _LOGGER.debug("Wrote %s day(s) into %s", len(statistics), sid)
        if gone or sid not in self._compared:
            self._stored.pop(sid, None)  # look again in the next pass
            self._tidy.discard(sid)
        else:
            self._stored[sid] = (target, checked)
            self._tidy.add(sid)
        self._compared.add(sid)

    def _with_unknown(self, identifier: str, device: Device, part: str, rows: Rows) -> Rows:
        """Keep the quantity of stored days the diary knows nothing about, by taking it over.

        Left out are days of months the user took out again, and a day that is
        there twice because the time zone changed.
        """
        name = self._daily_parts[part][1]
        removed = device.removed.get(name, set())
        if name == TOTAL:
            removed = set().union(*device.removed.values())
        values = self._values[identifier][part]
        unknown = {
            day: state
            for start, (state, _) in rows.items()
            if is_number(state) and (day := stored_day(start)) not in values and month_label(day) not in removed
        }
        if unknown:
            device.kept.setdefault(part, {}).update(unknown)
            self._save_later()
            values.update(unknown)
            self._targets[identifier][part] = statistic_rows(values)
        return self._targets[identifier][part]

    def _with_latest(self, target: Rows, rows: Rows) -> Rows:
        """Keep the newest stored days while the diary has not caught up with them.

        After a restart today's value, or yesterday's shortly after midnight, is
        not known until the next fetch. Their rows stay; only their sum
        follows the days before. The same goes for days after today: the
        clock of a small computer can be behind after a power cut.
        """
        if not target:
            return target
        end = max(target)
        newest = stored_day(end)
        late = {
            start: state
            for start, (state, _) in rows.items()
            if is_number(state)
            and start > end
            and stored_day(start) > newest
            and self.today - stored_day(start) < READ_AGAIN
        }
        if not late:
            return target
        target, total = dict(target), target[end][1]
        for start, state in sorted(late.items()):
            total = round(total + state, 4)
            target[start] = (state, total)
        return target
