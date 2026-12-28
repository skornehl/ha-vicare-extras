"""What energy cost: tariffs per period applied to the quantity of each day.

Pure calculation, no Home Assistant. The quantities come from the diary
(diary.py); everything here is worked out again from them every time, so
a changed price never touches a quantity.

How the days and the month value of one circuit go together:

- Days are missing: the month minus the complete days is spread evenly over
  them, never below what such a day has measured already. They are estimated.
- All days are there: the days measured by the core sensors are scaled to the
  month. They are often a little low, because the last reading before midnight
  is missing. Only a difference of more than 5 % and more than one step of the
  API per day (see cost_kinds.py) counts as a real one and marks them as
  estimated. Days from Viessmann's own day list are never scaled.
- No month value: the measured days count, the others stay empty.

Viessmann stops its electricity lists for days now and then (issue #28), and
what was recorded then is wrong. With `careful` such days only count as sure
when Viessmann's own day list has them or its closed month agrees; until then
they are estimated. So is everything the running month fills, and a closed
month clearly below the days Viessmann listed itself is no value. A closed
month is only proof if its list was seen moving on, otherwise all its days
are estimated. Proof is also a month of 0, for days nothing else confirms (a
heating list in summer never moves), and a month clearly above the days
listed for it: then days the list shows as 0 had what is missing, as an
estimate.

Viessmann's value of a month counts first. A month the user entered
(gas_actions.py) counts where Viessmann has none; it never wins against days
that were measured, a real difference is only reported. Last comes what
Viessmann showed while the month was running: it only fills missing days.
"""

from __future__ import annotations

from calendar import isleap, monthrange
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from enum import Enum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .prices import DayPrice

CONF_VALID_FROM = "valid_from"
CONF_CALORIFIC = "calorific_value"
CONF_Z_NUMBER = "z_number"
CONF_PRICE = "price"
# Electricity: a sensor with the current price per kWh; `price` is then the
# replacement while the sensor has none. 1.9.0 reads `price` only.
CONF_PRICE_ENTITY = "price_entity"
CONF_STANDING_CHARGE = "standing_charge"
# The factor from the gas bill: {kwh, from, to, factor when it was entered}
CONF_BILL = "bill"
CONF_BILL_KWH = "kwh"
CONF_BILL_FROM = "from"
CONF_BILL_TO = "to"
CONF_BILL_FACTOR = "factor"

# kWh per m³ a gas can have; outside of it a number is wrong.
FACTOR_MIN, FACTOR_MAX = 5, 15

M3 = "m³"
KWH = "kWh"

# Circuits of a device. Costs use `total` only where it is more than the others.
HEATING, HOT_WATER, TOTAL = "heating", "dhw", "total"

# Sources of a day's value, the best one first.
LIST = "list"  # Viessmann's day list
OWN = "own"  # our own daily statistic (statistics_import.py), the same values but older
CORE_LIST = "core_list"  # "today" sensor of the core integration, from the day list
CORE_SUMMARY = "core_summary"  # ... and from the summary
RUNNING = "running"  # last value seen on the day itself
SOURCES = (LIST, OWN, CORE_LIST, CORE_SUMMARY, RUNNING)
_RANK = {source: rank for rank, source in enumerate(SOURCES)}
_VIESSMANN = frozenset({LIST, OWN})
_RECORDED = frozenset({OWN, CORE_LIST, CORE_SUMMARY})

REAL_DEVIATION = 0.05

# Periods in the `history` of a sensor, the newest ones.
HISTORY = {"day": 31, "month": 24, "year": 10, "season": 10}


# ---------------------------------------------------------------- tariffs


@dataclass(frozen=True, slots=True)
class Bill:
    """Energy of a billing period, to work out the factor from it."""

    kwh: float
    first: date
    last: date

    @property
    def key(self) -> str:
        return f"{self.first}/{self.last}/{self.kwh}"


@dataclass(frozen=True, slots=True)
class Tariff:
    """Prices from a date on, until the next tariff starts."""

    valid_from: date
    price: float  # per kWh, gross
    # kWh per m³; None if it was entered for a device in kWh. With a bill the
    # last one worked out.
    factor: float | None
    standing_charge: float = 0.0  # per year, gross
    bill: Bill | None = None
    # Sensor the price comes from; `price` then only counts while it has none.
    price_entity: str | None = None

    def standing_per_day(self, day: date) -> float:
        return self.standing_charge / year_length(day.year)


def conversion_factor(data: Mapping[str, Any]) -> float | None:
    """kWh per m³: calorific value x state number; without the latter the value is the factor."""
    calorific = data.get(CONF_CALORIFIC)
    if calorific is None:
        return None
    return float(calorific) * float(data.get(CONF_Z_NUMBER) or 1)


def read_bill(data: Mapping[str, Any]) -> Bill:
    return Bill(
        float(data[CONF_BILL_KWH]),
        date.fromisoformat(data[CONF_BILL_FROM]),
        date.fromisoformat(data[CONF_BILL_TO]),
    )


def read_tariff(data: Mapping[str, Any]) -> Tariff:
    """The tariff stored in one config subentry."""
    bill = data.get(CONF_BILL)
    return Tariff(
        date.fromisoformat(data[CONF_VALID_FROM]),
        float(data[CONF_PRICE]),
        float(bill[CONF_BILL_FACTOR]) if bill else conversion_factor(data),
        float(data.get(CONF_STANDING_CHARGE) or 0),
        read_bill(bill) if bill else None,
        data.get(CONF_PRICE_ENTITY) or None,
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
    """Quantity of one day as one source saw it."""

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
    """Quantity of one day that counts."""

    value: float
    estimated: bool = False


def _spread(
    days: list[date], measured: Mapping[date, Measured], rest: float, careful: bool = False
) -> dict[date, Quantity]:
    """Spread `rest` evenly, but no day gets less than it has measured already.

    If there is nothing left, a day without any is not an estimate, unless `careful`.
    """
    nothing = abs(rest) < 1e-6 and not careful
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
    """Whether Viessmann's month is not a value: 0, although the days have some."""
    return month == 0 and any(m.complete and m.value > 0 for m in measured)


def really_differs(month: float, total: float, days: int, step: float) -> bool:
    """Whether a month and the sum of its days differ by more than the API's rounding.

    `step` is the smallest step of the API in the unit of the device.
    """
    difference = abs(month - total)
    return difference > REAL_DEVIATION * month and difference > step * days + 1e-9


def merge_month(
    measured: Mapping[date, Measured],
    first: date,
    last: date,
    month: float | None,
    step: float,
    source: Source = Source.VIESSMANN,
    careful: bool = False,
    sure: bool = True,
) -> dict[date, Quantity]:
    """Quantity of each day from `first` to `last`, see the module doc.

    `last` is the last day of the month, or today in the running month. With
    `careful`, a Viessmann month that is not `sure` makes its days estimates,
    but for those a running day list showed.
    """
    out = _merge_month(measured, first, last, month, step, source, careful, sure)
    if careful and month is not None and source is Source.VIESSMANN and not sure:
        # What a running day list showed stays sure.
        return {
            day: quantity if (known := measured.get(day)) and known.source == LIST and known.complete
            else replace(quantity, estimated=True)
            for day, quantity in out.items()
        }
    return out


def _merge_month(
    measured: Mapping[date, Measured],
    first: date,
    last: date,
    month: float | None,
    step: float,
    source: Source,
    careful: bool,
    sure: bool,
) -> dict[date, Quantity]:
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    full = {day: measured[day].value for day in days if day in measured and measured[day].complete}
    # A 0 the user entered is a value, but takes nothing away from what was measured.
    reset = source is not Source.IMPORTED and was_reset(month, (measured[day] for day in full))
    if careful and month is not None and source is Source.VIESSMANN:
        listed = sum(value for day, value in full.items() if measured[day].source == LIST)
        reset |= listed > month and really_differs(month, listed, len(days), step)

    def unsure(day: date) -> bool:
        return careful and measured[day].source in _RECORDED

    if month is None or reset:
        return {
            day: Quantity(measured[day].value, not measured[day].complete or unsure(day))
            for day in days
            if day in measured
        }
    out = {day: Quantity(value, unsure(day)) for day, value in full.items()}
    total = sum(full.values())
    proof = careful and sure and source is Source.VIESSMANN
    if open_days := [day for day in days if day not in full]:
        # A month that is proof and leaves nothing over makes days of 0 sure.
        return out | _spread(open_days, measured, month - total, careful and not proof)
    exact = {LIST} if careful else _VIESSMANN
    core = {day: value for day, value in full.items() if measured[day].source not in exact}
    if source is Source.RUNNING:
        return out
    real = really_differs(month, total, len(days), step)
    if proof and month > total:
        # Days of 0 get what the month has more, as estimates: a list that lost
        # days shows them as 0, and so does a recorder sensor that stood still.
        lost = [day for day, value in full.items() if value == 0 and day not in core] if real else []
        recorded = [day for day, value in core.items() if value == 0]
        if month - total <= step * len(recorded):
            recorded = []
        if zeros := lost + recorded:
            rest = (month - total) / len(zeros)
            return (
                out
                | {day: Quantity(rest, True) for day in zeros}
                | {day: Quantity(value, real) for day, value in core.items() if day not in zeros}
            )
        if real and not core:
            return {day: replace(quantity, estimated=True) for day, quantity in out.items()}
    if not core:
        return out
    if month == 0 or abs(month - total) < 1e-6:
        return {day: Quantity(value) for day, value in full.items()}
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
    step: float,
    today: date,
    running_months: Mapping[str, tuple[float, date]] | None = None,
    imported: Mapping[str, float] | None = None,
    careful: bool = False,
    unsure: Collection[str] = (),
) -> dict[date, Quantity]:
    """Quantity of every known day up to today, one circuit.

    `unsure`: closed months that are no proof of their days, see merge_month.

    `measured` includes today's so far, if known. `running_months` has the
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
            out |= merge_month(days, first, last, months[label], step, careful=careful, sure=label not in unsure)
            continue
        if label in imported:
            out |= merge_month(days, first, last, imported[label], step, Source.IMPORTED)
            continue
        running = running_months.get(label)
        until = min(running[1], last) if running else last
        out |= merge_month(days, first, until, running[0] if running else None, step, Source.RUNNING, careful)
        out |= merge_month(days, until + timedelta(days=1), last, None, step, careful=careful)
    return dict(sorted(out.items()))


# How an entered month is used, see check_month.
WHOLE_MONTH = "whole_month"
MISSING_DAYS = "missing_days"
NOT_NEEDED = "not_needed"


def check_month(
    measured: Mapping[date, Measured], label: str, value: float, viessmann: float | None, step: float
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
        known, differs = viessmann, really_differs(viessmann, value, length, step)
    elif len(days) == length or total > value:
        # The same comparison as in merge_month.
        known, differs = total, really_differs(value, total, length, step)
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
    """Quantity and cost of one day of one device."""

    quantity: float  # in the unit of the device
    kwh: float
    heating: float
    hot_water: float
    energy: float  # all of it; more than heating + hot water where `total` counts
    standing: float
    estimated: bool = False
    incomplete: bool = False  # a circuit has no value on this day
    sensor_price: bool = False  # the price is the average of a sensor on this day
    metered: bool = False  # the quantity is what a meter of the device counted
    rod_kwh: float = 0.0  # of it the heating rod, where it has a meter of its own
    rod_cost: float = 0.0

    @property
    def total(self) -> float:
        return self.energy + self.standing


def used_range(circuits: Iterable[Mapping[date, Quantity]], last_seen: date | None = None) -> Range | None:
    """First day a device used any, and the last one it was there.

    Not the last one it used any: a boiler that only heats is off in summer,
    but not gone.
    """
    days = [day for quantities in circuits for day, q in quantities.items() if q.value > 0]
    return (min(days), max(max(days), last_seen or max(days))) if days else None


def standing_charge(tariff: Tariff, day: date, others: Iterable[Range]) -> float:
    """Standing charge of one day.

    It belongs to the meter, not to a device: left out on days another
    device was in use too (`others`: their first and last day).
    """
    if any(first <= day <= last for first, last in others):
        return 0.0
    return tariff.standing_per_day(day)


@dataclass(frozen=True, slots=True)
class DayUse:
    """All that one device used on one day, as the costs count it."""

    quantity: float
    estimated: bool
    incomplete: bool  # a circuit has no value on this day


def daily_use(
    heating: Mapping[date, Quantity],
    hot_water: Mapping[date, Quantity],
    total: Mapping[date, Quantity] | None,
    entered_only: Collection[str] = (),
    strict: bool = False,
) -> dict[date, DayUse]:
    """Quantity of every day with any value.

    `total` is given for devices that use more than heating + hot water.
    `entered_only` names the circuits the device itself knows nothing of: they
    count where the user entered months, and are not missing anywhere else.
    A circuit the device reports, but not for a single day (only a year value,
    for example), is missing on every day if `strict`: for a bill, and for
    electricity. The costs of gas go without it, they would otherwise never be
    complete.
    """
    parts = [
        part
        for name, part in (("heating", heating), ("dhw", hot_water))
        if (part or strict) and name not in entered_only
    ]
    out: dict[date, DayUse] = {}
    for day in sorted(heating.keys() | hot_water.keys() | (total or {}).keys()):
        known = [part[day] for part in (heating, hot_water) if day in part]
        incomplete = any(day not in part for part in parts)
        if total is not None:
            incomplete = day not in total
            if day in total:
                known.append(total[day])
        quantity = total[day].value if total and day in total else sum(q.value for q in known)
        out[day] = DayUse(quantity, any(q.estimated for q in known), incomplete)
    return out


@dataclass(slots=True)
class BillCheck:
    """The gas of a billing period; bills are for gas only."""

    bill: Bill
    quantity: float = 0.0  # m³
    estimated_days: int = 0
    missing: list[date] = field(default_factory=list)
    # A device that reports kWh burned gas too: its share of the bill is not known.
    mixed: bool = False
    # Last month with estimated days; while it runs they change with every poll.
    estimated_until: str = ""

    @property
    def days(self) -> int:
        return (self.bill.last - self.bill.first).days + 1

    @property
    def raw_factor(self) -> float | None:
        """kWh per m³, plausible or not; None without all the gas."""
        if self.missing or self.mixed or self.quantity <= 0:
            return None
        return self.bill.kwh / self.quantity

    @property
    def factor(self) -> float | None:
        factor = self.raw_factor
        return factor if factor is not None and FACTOR_MIN <= factor <= FACTOR_MAX else None


def check_bill(bill: Bill, devices: Iterable[tuple[Mapping[date, DayUse], Range | None, str]]) -> BillCheck:
    """Add up the gas of a billing period; `devices` holds (gas, days in use, unit).

    It is the gas the costs are worked out from, so with this factor their kWh
    are those of the bill. Several devices in m³ are one sum, whoever burned
    it. Estimated days count; a day is missing if no device has a value for
    it, or one that was in use has none.
    """
    devices = list(devices)
    check = BillCheck(bill)
    for i in range(check.days):
        day = bill.first + timedelta(days=i)
        values: list[DayUse] = []
        complete = True
        for gas, used, unit in devices:
            value = gas.get(day)
            if value is not None and not value.incomplete:
                values.append(value)
                check.mixed |= unit != M3 and value.quantity > 0
            elif used is not None and used[0] <= day <= used[1]:
                complete = False
        if not values or not complete:
            check.missing.append(day)
            continue
        check.quantity += sum(value.quantity for value in values)
        if any(value.estimated for value in values):
            check.estimated_days += 1
            check.estimated_until = month_label(day)
    return check


@dataclass(frozen=True, slots=True)
class Metered:
    """A day whose quantities a meter of the device counted."""

    # kWh of the heating rod in them that a meter of its own counted
    rod_kwh: float = 0.0
    # Heating, hot water and of them the rod at the price of each five minutes;
    # None: the quantities × the price of the day
    costs: tuple[float, float, float] | None = None


def daily_costs(
    heating: Mapping[date, Quantity],
    hot_water: Mapping[date, Quantity],
    total: Mapping[date, Quantity] | None,
    unit: str,
    tariffs: list[Tariff],
    others: Iterable[Range] = (),
    entered_only: Collection[str] = (),
    strict: bool = False,
    prices: Mapping[str, Mapping[date, DayPrice]] | None = None,
    metered: Mapping[date, Metered] | None = None,
) -> dict[date, DayCost]:
    """Cost of every day that has a tariff and any value, see daily_use.

    `metered`: the days whose quantities a meter of the device counted. With
    a price from a sensor they have their costs per five minutes: no estimate.

    `prices`: the average of each day by sensor, for tariffs with a price from
    a sensor (prices.py). Nobody knows at which time of the day the quantity
    was used, so such a day is always an estimate.
    """
    others = list(others)
    out: dict[date, DayCost] = {}
    for day, use in daily_use(heating, hot_water, total, entered_only, strict).items():
        tariff = tariff_on(tariffs, day)
        factor = 1.0 if unit == KWH else tariff.factor if tariff else None
        if tariff is None or factor is None:
            continue
        price, known = tariff.price, None
        if tariff.price_entity is not None:
            known = (prices or {}).get(tariff.price_entity, {}).get(day)
            if known is not None:
                price = known.with_replacement(tariff.price)
        per_unit = factor * price
        counted = (metered or {}).get(day)
        if counted is not None and counted.costs is not None and tariff.price_entity is not None:
            for_heating, for_hot_water, for_rod = counted.costs
            out[day] = DayCost(
                quantity=use.quantity,
                kwh=use.quantity * factor,
                heating=for_heating,
                hot_water=for_hot_water,
                energy=for_heating + for_hot_water,
                standing=standing_charge(tariff, day, others),
                estimated=use.estimated,
                incomplete=use.incomplete,
                sensor_price=True,
                metered=True,
                rod_kwh=counted.rod_kwh,
                rod_cost=for_rod,
            )
            continue
        out[day] = DayCost(
            quantity=use.quantity,
            kwh=use.quantity * factor,
            heating=heating[day].value * per_unit if day in heating else 0.0,
            hot_water=hot_water[day].value * per_unit if day in hot_water else 0.0,
            energy=use.quantity * per_unit,
            standing=standing_charge(tariff, day, others),
            estimated=use.estimated or tariff.price_entity is not None,
            incomplete=use.incomplete,
            sensor_price=known is not None,
            metered=counted is not None,
            rod_kwh=counted.rod_kwh if counted is not None else 0.0,
            rod_cost=counted.rod_kwh * per_unit if counted is not None else 0.0,
        )
    return out


@dataclass(slots=True)
class Period:
    """Quantity and cost of one day, month, year or heating season."""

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
    sensor_price_days: int = 0
    metered_days: int = 0
    rod_kwh: float = 0.0
    rod_cost: float = 0.0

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
        self.sensor_price_days += day.sensor_price
        self.metered_days += day.metered
        self.rod_kwh += day.rod_kwh
        self.rod_cost += day.rod_cost


@dataclass(slots=True)
class Periods:
    """All periods of one device by label, oldest first."""

    day: dict[str, Period] = field(default_factory=dict)
    month: dict[str, Period] = field(default_factory=dict)
    year: dict[str, Period] = field(default_factory=dict)
    # Only with a month the heating season starts with
    season: dict[str, Period] = field(default_factory=dict)


def season_label(day: date, start: int) -> str:
    """Heating season of a day, twelve months from the month `start` on: 2026/27."""
    year = day.year if day.month >= start else day.year - 1
    return f"{year}/{(year + 1) % 100:02d}"


def _length(first: date, last: date, until: date) -> int:
    """Days of a period, in the running one up to `until`."""
    return (min(last, until) - first).days + 1


def summarize(costs: Mapping[date, DayCost], today: date, season_start: int | None = None) -> Periods:
    """Costs per day, month and year, and per heating season with the month it starts with."""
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
        if season_start is not None:
            out.season.setdefault(season_label(day, season_start), Period()).add(cost)
    for period in out.day.values():
        period.missing_days = period.incomplete_days
    ranges = [(period, *month_days(label)) for label, period in out.month.items()]
    ranges += [(period, date(int(label), 1, 1), date(int(label), 12, 31)) for label, period in out.year.items()]
    if season_start is not None:
        for label, period in out.season.items():
            first = date(int(label[:4]), season_start, 1)
            ranges.append((period, first, first.replace(year=first.year + 1) - timedelta(days=1)))
    for period, first, last in ranges:
        period.missing_days = _length(first, last, until) - period.days + period.incomplete_days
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
    Only with one tariff for the whole year: the rest cannot be split between two prices.
    Not with a price from a sensor either. It is not written
    to the daily statistics, nobody knows on which days it was used.
    """
    others = list(others)
    for label in sorted({year for values in years.values() for year in values}):
        year = int(label)
        first, last = date(year, 1, 1), date(year, 12, 31)
        tariff = tariff_on(tariffs, first)
        if year >= today.year or tariff is None or tariff_on(tariffs, last) is not tariff:
            continue
        if tariff.price_entity is not None:
            continue  # no price for days nobody knows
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
        # Where `total` counts, some of it is neither heating nor hot water.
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
