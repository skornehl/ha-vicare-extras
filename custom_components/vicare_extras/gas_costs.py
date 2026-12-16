"""What the gas cost: tariffs per period applied to the gas of each day.

Pure calculation, no Home Assistant. The quantities come from the diary
(gas_diary.py); everything here is worked out again from them every time, so
a changed price never touches a quantity.

How the days and the month value of one circuit go together:

- Days are missing: the month minus the complete days is spread evenly over
  them, never below what such a day has measured already. They are estimated.
- All days are there: the days measured by the core sensors are scaled to the
  month. They are often a little low, because the last reading before midnight
  is missing. Only a difference of more than 5 % and more than one step of the
  API per day (0.1 m³ or 1 kWh) counts as a real one and marks them as
  estimated. Days from Viessmann's own day list are never scaled.
- No month value: the measured days count, the others stay empty.

Viessmann's value of a month counts first. A month the user entered
(gas_actions.py) counts where Viessmann has none; it never wins against days
that were measured, a real difference is only reported. Last comes what
Viessmann showed while the month was running: it only fills missing days.
"""

from __future__ import annotations

from calendar import isleap, monthrange
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import Enum
from typing import Any

CONF_VALID_FROM = "valid_from"
CONF_CALORIFIC = "calorific_value"
CONF_Z_NUMBER = "z_number"
CONF_PRICE = "price"
CONF_STANDING_CHARGE = "standing_charge"

M3 = "m³"
KWH = "kWh"

# Sources of a day's gas, the best one first.
LIST = "list"  # Viessmann's day list
OWN = "own"  # our own gas statistic (statistics_import.py), the same values but older
CORE_LIST = "core_list"  # "today" sensor of the core integration, from the day list
CORE_SUMMARY = "core_summary"  # ... and from the summary
RUNNING = "running"  # last value seen on the day itself
SOURCES = (LIST, OWN, CORE_LIST, CORE_SUMMARY, RUNNING)
_RANK = {source: rank for rank, source in enumerate(SOURCES)}
_VIESSMANN = frozenset({LIST, OWN})

# Smallest step of the API per unit.
STEP = {M3: 0.1, KWH: 1.0}
REAL_DEVIATION = 0.05

# Periods in the `history` of a sensor, the newest ones.
HISTORY = {"day": 31, "month": 24, "year": 10}


# ---------------------------------------------------------------- tariffs


@dataclass(frozen=True, slots=True)
class Tariff:
    """Prices from a date on, until the next tariff starts."""

    valid_from: date
    price: float  # per kWh, gross
    factor: float | None  # kWh per m³; None if it was entered for a device in kWh
    standing_charge: float = 0.0  # per year, gross

    def standing_per_day(self, day: date) -> float:
        return self.standing_charge / year_length(day.year)


def conversion_factor(data: Mapping[str, Any]) -> float | None:
    """kWh per m³: calorific value x state number; without the latter the value is the factor."""
    calorific = data.get(CONF_CALORIFIC)
    if calorific is None:
        return None
    return float(calorific) * float(data.get(CONF_Z_NUMBER) or 1)


def read_tariff(data: Mapping[str, Any]) -> Tariff:
    """The tariff stored in one config subentry."""
    return Tariff(
        date.fromisoformat(data[CONF_VALID_FROM]),
        float(data[CONF_PRICE]),
        conversion_factor(data),
        float(data.get(CONF_STANDING_CHARGE) or 0),
    )


def year_length(year: int) -> int:
    return 366 if isleap(year) else 365


def tariff_on(tariffs: list[Tariff], day: date) -> Tariff | None:
    """The tariff of a day; `tariffs` is sorted by date."""
    current = None
    for tariff in tariffs:
        if tariff.valid_from > day:
            break
        current = tariff
    return current


# ------------------------------------------------------------- quantities


@dataclass(frozen=True, slots=True)
class Measured:
    """Gas of one day as one source saw it."""

    value: float
    source: str
    complete: bool = True

    def beats(self, other: Measured | None) -> bool:
        """Whether this replaces `other`; exactly one source counts per day."""
        if other is None or self.source == other.source:
            return True
        if self.complete != other.complete:
            return self.complete
        if not self.complete:
            return self.value > other.value  # both too low, the higher one knows more
        return _RANK[self.source] < _RANK[other.source]


@dataclass(frozen=True, slots=True)
class Quantity:
    """Gas of one day that counts."""

    value: float
    estimated: bool = False


def _spread(days: list[date], measured: Mapping[date, Measured], rest: float) -> dict[date, Quantity]:
    """Spread `rest` evenly, but no day gets less than it has measured already.

    If there is nothing left, a day without gas is not an estimate.
    """
    nothing = abs(rest) < 1e-6
    floor = {day: measured[day].value if day in measured else 0.0 for day in days}
    out: dict[date, float] = {}
    while floor:
        level = max(rest, 0.0) / len(floor)
        above = [day for day, value in floor.items() if value > level]
        if not above:
            out.update(dict.fromkeys(floor, level))
            break
        for day in above:
            out[day] = floor.pop(day)
            rest -= out[day]
    return {day: Quantity(value, not (nothing and value == 0)) for day, value in out.items()}


class Source(Enum):
    """Where the value of a month comes from."""

    VIESSMANN = "viessmann"
    IMPORTED = "imported"
    RUNNING = "running"


def was_reset(month: float | None, measured: Iterable[Measured]) -> bool:
    """Whether Viessmann's month is not a value: 0, although there was gas."""
    return month == 0 and any(m.complete and m.value > 0 for m in measured)


def really_differs(month: float, total: float, days: int, unit: str) -> bool:
    """Whether a month and the sum of its days differ by more than the API's rounding."""
    difference = abs(month - total)
    return difference > REAL_DEVIATION * month and difference > STEP[unit] * days + 1e-9


def merge_month(
    measured: Mapping[date, Measured],
    first: date,
    last: date,
    month: float | None,
    unit: str,
    source: Source = Source.VIESSMANN,
) -> dict[date, Quantity]:
    """Gas of each day from `first` to `last`, see the module doc.

    `last` is the last day of the month, or today in the running month.
    """
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    full = {day: measured[day].value for day in days if day in measured and measured[day].complete}
    # A 0 the user entered is a value, but takes nothing away from what was measured.
    reset = source is not Source.IMPORTED and was_reset(month, (measured[day] for day in full))
    if month is None or reset:
        return {
            day: Quantity(measured[day].value, not measured[day].complete) for day in days if day in measured
        }
    out = {day: Quantity(value) for day, value in full.items()}
    total = sum(full.values())
    if open_days := [day for day in days if day not in full]:
        return out | _spread(open_days, measured, month - total)
    core = {day: value for day, value in full.items() if measured[day].source not in _VIESSMANN}
    if source is Source.RUNNING or month == 0 or not core or abs(month - total) < 1e-6:
        return out
    real = really_differs(month, total, len(days), unit)
    if real and source is Source.IMPORTED:
        return out
    core_total = sum(core.values())
    target = max(month - (total - core_total), 0.0)
    for day, value in core.items():
        out[day] = Quantity(value * target / core_total if core_total else target / len(core), real)
    return out


def month_label(day: date) -> str:
    return f"{day.year}-{day.month:02d}"


def month_days(label: str) -> tuple[date, date]:
    """First and last day of a month."""
    first = date.fromisoformat(f"{label}-01")
    return first, first.replace(day=monthrange(first.year, first.month)[1])


def daily_quantities(
    measured: Mapping[date, Measured],
    months: Mapping[str, float],
    unit: str,
    today: date,
    running_months: Mapping[str, tuple[float, date]] | None = None,
    imported: Mapping[str, float] | None = None,
) -> dict[date, Quantity]:
    """Gas of every known day up to today, one circuit.

    `measured` includes today's gas so far, if known. `running_months` has the
    last value Viessmann had for a month while it was running, and the day it
    was seen: it says nothing about the days after. It is still used after the
    month until the closed value is there.
    """
    running_months, imported = running_months or {}, imported or {}
    by_month: dict[str, dict[date, Measured]] = {}
    for day, value in measured.items():
        if day <= today:
            by_month.setdefault(month_label(day), {})[day] = value
    now = month_label(today)
    out: dict[date, Quantity] = {}
    for label in sorted(by_month.keys() | months.keys() | running_months.keys() | imported.keys()):
        if label > now:
            continue
        days = by_month.get(label, {})
        first, last = month_days(label)
        if label == now:
            # Without a value for today it is not missing, the day just started.
            last = today if today in days else today - timedelta(days=1)
        if label in months and not (label in imported and was_reset(months[label], days.values())):
            out |= merge_month(days, first, last, months[label], unit)
            continue
        if label in imported:
            out |= merge_month(days, first, last, imported[label], unit, Source.IMPORTED)
            continue
        running = running_months.get(label)
        until = min(running[1], last) if running else last
        out |= merge_month(days, first, until, running[0] if running else None, unit, Source.RUNNING)
        out |= merge_month(days, until + timedelta(days=1), last, None, unit)
    return dict(sorted(out.items()))


# How an entered month is used, see check_month.
WHOLE_MONTH = "whole_month"
MISSING_DAYS = "missing_days"
NOT_NEEDED = "not_needed"


def check_month(
    measured: Mapping[date, Measured], label: str, value: float, viessmann: float | None, unit: str
) -> dict[str, Any]:
    """How an entered month is used, and how far it is off from what is known.

    `difference` is the entered value minus Viessmann's month, or minus the
    days if all of them were measured. If what was measured, also on
    incomplete days, is already more gas than the whole month, it is that
    (negative) difference.
    """
    first, last = month_days(label)
    length = (last - first).days + 1
    here = [m for day, m in measured.items() if first <= day <= last]
    days = [m for m in here if m.complete]
    total = sum(m.value for m in here)
    if was_reset(viessmann, here):
        viessmann = None
    if viessmann is not None:
        known, differs = viessmann, really_differs(viessmann, value, length, unit)
    elif len(days) == length or total > value:
        # The same comparison as in merge_month.
        known, differs = total, really_differs(value, total, length, unit)
    else:
        known, differs = None, False
    return {
        "value": value,
        "use": NOT_NEEDED
        if viessmann is not None or len(days) == length
        else MISSING_DAYS
        if days
        else WHOLE_MONTH,
        "measured_days": len(days),
        "measured": round(total, 3),
        "viessmann": viessmann,
        "difference": None if known is None else round(value - known, 3),
        "differs": differs,
    }


# ------------------------------------------------------------------ costs

# First and last day a device was in use.
type Range = tuple[date, date]


@dataclass(frozen=True, slots=True)
class DayCost:
    """Gas and cost of one day of one device."""

    quantity: float  # in the unit of the device
    kwh: float
    heating: float
    hot_water: float
    energy: float  # all gas; more than heating + hot water with a fuel cell
    standing: float
    estimated: bool = False
    incomplete: bool = False  # a circuit has no value on this day

    @property
    def total(self) -> float:
        return self.energy + self.standing


def used_range(circuits: Iterable[Mapping[date, Quantity]], last_seen: date | None = None) -> Range | None:
    """First day a device burned gas, and the last one it was there.

    Not the last one it burned gas: a boiler that only heats is off in summer,
    but not gone.
    """
    days = [day for quantities in circuits for day, q in quantities.items() if q.value > 0]
    return (min(days), max(max(days), last_seen or max(days))) if days else None


def standing_charge(tariff: Tariff, day: date, others: Iterable[Range]) -> float:
    """Standing charge of one day.

    It belongs to the meter, not to a device: left out on days another gas
    device was in use too (`others`: their first and last day).
    """
    if any(first <= day <= last for first, last in others):
        return 0.0
    return tariff.standing_per_day(day)


def daily_costs(
    heating: Mapping[date, Quantity],
    hot_water: Mapping[date, Quantity],
    total: Mapping[date, Quantity] | None,
    unit: str,
    tariffs: list[Tariff],
    others: Iterable[Range] = (),
    entered_only: Collection[str] = (),
) -> dict[date, DayCost]:
    """Cost of every day that has a tariff and any gas value.

    `total` is given for devices that burn more than heating + hot water.
    `entered_only` names the circuits the device itself knows nothing of: they
    count where the user entered months, and are not missing anywhere else.
    """
    parts = [part for name, part in (("heating", heating), ("dhw", hot_water)) if part and name not in entered_only]
    others = list(others)
    out: dict[date, DayCost] = {}
    for day in sorted(heating.keys() | hot_water.keys() | (total or {}).keys()):
        tariff = tariff_on(tariffs, day)
        factor = 1.0 if unit == KWH else tariff.factor if tariff else None
        if tariff is None or factor is None:
            continue
        known = [part[day] for part in (heating, hot_water) if day in part]
        everything = total.get(day) if total else None
        if everything is not None:
            quantity = everything.value
            known.append(everything)
        else:
            quantity = sum(q.value for q in known)
        per_unit = factor * tariff.price
        out[day] = DayCost(
            quantity=quantity,
            kwh=quantity * factor,
            heating=heating[day].value * per_unit if day in heating else 0.0,
            hot_water=hot_water[day].value * per_unit if day in hot_water else 0.0,
            energy=quantity * per_unit,
            standing=standing_charge(tariff, day, others),
            estimated=any(q.estimated for q in known),
            incomplete=everything is None
            and (total is not None or any(day not in part for part in parts)),
        )
    return out


@dataclass(slots=True)
class Period:
    """Gas and cost of one day, month or year."""

    quantity: float = 0.0
    kwh: float = 0.0
    heating: float = 0.0
    hot_water: float = 0.0
    energy: float = 0.0
    standing: float = 0.0
    days: int = 0
    estimated_days: int = 0
    incomplete_days: int = 0
    missing_days: int = 0

    @property
    def cost(self) -> float:
        return self.energy + self.standing

    @property
    def estimated(self) -> bool:
        return self.estimated_days > 0

    def add(self, day: DayCost) -> None:
        self.quantity += day.quantity
        self.kwh += day.kwh
        self.heating += day.heating
        self.hot_water += day.hot_water
        self.energy += day.energy
        self.standing += day.standing
        self.days += 1
        self.estimated_days += day.estimated
        self.incomplete_days += day.incomplete


@dataclass(slots=True)
class Periods:
    """All periods of one device by label, oldest first."""

    day: dict[str, Period] = field(default_factory=dict)
    month: dict[str, Period] = field(default_factory=dict)
    year: dict[str, Period] = field(default_factory=dict)


def _length(label: str, until: date) -> int:
    """Days in a month or year, in the running one up to `until`."""
    if len(label) == 4:
        first, last = date(int(label), 1, 1), date(int(label), 12, 31)
    else:
        first, last = month_days(label)
    return (min(last, until) - first).days + 1


def summarize(costs: Mapping[date, DayCost], today: date) -> Periods:
    """Costs per day, month and year."""
    out = Periods()
    # The day may have just begun; it is not missing then.
    until = today if today in costs else today - timedelta(days=1)
    for day, cost in costs.items():
        for periods, label in (
            (out.day, day.isoformat()),
            (out.month, month_label(day)),
            (out.year, str(day.year)),
        ):
            periods.setdefault(label, Period()).add(cost)
    for label, period in out.day.items():
        period.missing_days = period.incomplete_days
    for label, period in [*out.month.items(), *out.year.items()]:
        period.missing_days = _length(label, until) - period.days + period.incomplete_days
    return out


def fill_years(
    periods: Periods,
    quantities: Mapping[str, Mapping[date, Quantity]],
    years: Mapping[str, Mapping[str, float]],
    unit: str,
    tariffs: list[Tariff],
    today: date,
    others: Iterable[Range] = (),
) -> None:
    """Complete a closed year from Viessmann's year values, only for the sensor.

    `quantities` and `years` hold the known days and the year values by
    circuit. A year value below the days known counts as much as the days, and
    so does a circuit that is not in `years`.
    Only with one tariff for the whole year: the rest cannot be split between two prices. It is not written
    to the daily statistics, nobody knows on which days the gas was used.
    """
    others = list(others)
    for label in sorted({year for values in years.values() for year in values}):
        year = int(label)
        first, last = date(year, 1, 1), date(year, 12, 31)
        tariff = tariff_on(tariffs, first)
        if year >= today.year or tariff is None or tariff_on(tariffs, last) is not tariff:
            continue
        factor = 1.0 if unit == KWH else tariff.factor
        length = (last - first).days + 1
        period = periods.year.get(label) or Period(missing_days=length)
        values = {circuit: v[label] for circuit, v in years.items() if label in v}
        if factor is None or not period.missing_days or len(values) < len(years):
            continue
        used = {
            circuit: sum(q.value for day, q in days.items() if day.year == year)
            for circuit, days in quantities.items()
        }
        used |= {circuit: max(value, used.get(circuit, 0.0)) for circuit, value in values.items()}
        # A fuel cell burns gas that is neither heating nor hot water.
        parts = used.get("heating", 0.0) + used.get("dhw", 0.0)
        quantity = max(used.get("total", 0.0), parts)
        per_unit = factor * tariff.price
        periods.year[label] = Period(
            quantity=quantity,
            kwh=quantity * factor,
            heating=used.get("heating", 0.0) * per_unit,
            hot_water=used.get("dhw", 0.0) * per_unit,
            energy=quantity * per_unit,
            standing=sum(
                standing_charge(tariff, first + timedelta(days=i), others) for i in range(length)
            ),
            days=length,
            estimated_days=min(period.estimated_days + period.missing_days, length),
        )
    periods.year = dict(sorted(periods.year.items()))
