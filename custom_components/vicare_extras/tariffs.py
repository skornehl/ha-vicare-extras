"""Gas tariffs and bills: how they are checked and stored.

The dialog (config_flow.py) and the settings page (settings_page.py) use the
same rules. Nothing about the stored tariffs differs between them: a tariff is
a config subentry, and a bill is stored in every tariff that takes its factor
from it, with the factor worked out when it was stored.

Which tariffs a bill belongs to (plan_bill):

- a tariff takes the bill with the most days in common with it, and without any
  day in common the last one that ended before it, or else the first after it;
- a new bill goes to the tariffs it is now the best one for, if they already
  use a bill ("the last bill") or the bill covers at least half of the tariff's
  days, or the tariff at least half of the bill's days. A changed bill stays
  with its tariffs, and goes to those as well;
- a tariff that runs on and already has a bill of its own for an earlier time
  keeps it: the new bill would change the costs of the years before. If at
  least half of the new bill lies in it, a new tariff with the same prices
  begins on the first day of the new bill instead;
- a tariff whose bill is deleted takes its next best one. Without any it needs
  a calorific value first.

Between two bills that fit equally well the tariff keeps the one it has, else
the later one counts: never what happens to come first.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from math import isfinite
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.selector import NumberSelector, NumberSelectorConfig, NumberSelectorMode
from homeassistant.util import dt as dt_util

from .const import SUBENTRY_ELECTRICITY_METER, SUBENTRY_GAS_TARIFF
from .schema import vol
from .cost_kinds import ELECTRICITY_COSTS, GAS_COSTS, CostKind
from .costs import (
    CONF_BILL,
    CONF_BILL_FACTOR,
    CONF_BILL_FROM,
    CONF_BILL_KWH,
    CONF_BILL_TO,
    CONF_CALORIFIC,
    CONF_PRICE,
    CONF_PRICE_ENTITY,
    CONF_VALID_FROM,
    FACTOR_MAX,
    FACTOR_MIN,
    KWH,
    Bill,
    BillCheck,
    conversion_factor,
    read_bill,
)
from .meter import CONF_DEVICE
from .prices import unit_factor

if TYPE_CHECKING:
    from .coordinator import ViCareExtrasCoordinator


def number(unit: str | None = None, low: float = 0, high: float | None = None) -> NumberSelector:
    """A number field; also the check of what the page sends."""
    config = NumberSelectorConfig(min=low, step="any", mode=NumberSelectorMode.BOX)
    if high is not None:
        config["max"] = high
    if unit is not None:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def finite(low: float = 0, high: float | None = None) -> Any:
    """What the page sends for a number: a real one, not a text, not NaN or infinite.

    The selectors of the dialog take texts too, which a form never sends.
    """

    def check(value: Any) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
            raise vol.Invalid("expected a number")
        if value < low or (high is not None and value > high):
            raise vol.Invalid("out of range")
        return float(value)

    return check


def boolean(value: Any) -> bool:
    """Only true or false: "false" is no answer to a switch."""
    if not isinstance(value, bool):
        raise vol.Invalid("expected true or false")
    return value


def day_ranges(days: Sequence[date]) -> str:
    """Days as ranges, at most three of them: 2025-03-01 – 2025-03-12, 2025-04-02."""
    runs = ranges(days)
    shown = [first.isoformat() if first == last else f"{first} – {last}" for first, last in runs[:3]]
    return ", ".join([*shown, "…"] if len(runs) > 3 else shown)


def ranges(days: Iterable[date]) -> list[tuple[date, date]]:
    """Days as (first, last) of the runs without a gap."""
    out: list[list[date]] = []
    for day in sorted(days):
        if out and day == out[-1][1] + timedelta(days=1):
            out[-1][1] = day
        else:
            out.append([day, day])
    return [(first, last) for first, last in out]


def kind_tariffs(entry: ConfigEntry, kind: CostKind) -> list[ConfigSubentry]:
    """The tariffs of one kind of energy, the oldest one first."""
    return sorted(
        (subentry for subentry in entry.subentries.values() if subentry.subentry_type == kind.subentry_type),
        key=lambda subentry: str(subentry.data[CONF_VALID_FROM]),
    )


def gas_tariffs(entry: ConfigEntry) -> list[ConfigSubentry]:
    """The gas tariffs of the entry, the oldest one first."""
    return kind_tariffs(entry, GAS_COSTS)


def metered_devices(entry: ConfigEntry | None) -> set[str]:
    """The devices that have an electricity meter."""
    if entry is None:
        return set()
    return {
        str(subentry.data[CONF_DEVICE])
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_ELECTRICITY_METER
    }


def kind_units(coordinator: ViCareExtrasCoordinator, kind: CostKind) -> set[str]:
    """Units the devices report a kind of energy in, also those that are only in the diary."""
    units = {unit for dev in coordinator.data.values() if (unit := kind.unit(dev.features))}
    if kind is ELECTRICITY_COSTS and metered_devices(coordinator.config_entry):
        # A meter counts for a device that reports no electricity itself.
        units.add(KWH)
    if (tracker := coordinator.costs.get(kind.name)) is not None:
        units |= {device.unit for device in tracker.diary.devices.values()}
    return units


def gas_units(coordinator: ViCareExtrasCoordinator) -> set[str]:
    """Units the devices report gas in, also those that are only in the diary."""
    return kind_units(coordinator, GAS_COSTS)


def tariff_title(data: Mapping[str, Any], currency: str) -> str:
    """ISO date first, so the tariffs are listed in order."""
    if sensor := data.get(CONF_PRICE_ENTITY):
        return f"{data[CONF_VALID_FROM]}: {sensor}"
    return f"{data[CONF_VALID_FROM]}: {data[CONF_PRICE]:g} {currency}/kWh"


def check_price_entity(hass: HomeAssistant, entity_id: str) -> str | None:
    """What is wrong with a sensor as the source of the electricity price, None if it can be used.

    It has to show the currency of Home Assistant per kWh or MWh, and the
    recorder has to keep its states: the costs are worked out from them.
    """
    state = hass.states.get(entity_id)
    registered = er.async_get(hass).async_get(entity_id)
    if state is None and registered is None:
        return "price_entity_missing"
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state is not None else None
    if unit is None and registered is not None:
        unit = registered.unit_of_measurement
    if unit_factor(unit, hass.config.currency) is None:
        return "price_unit"
    if "recorder" not in hass.config.components:
        return "price_not_recorded"
    # Imported here: it needs the recorder.
    from homeassistant.components.recorder import is_entity_recorded

    if not is_entity_recorded(hass, entity_id):
        return "price_not_recorded"
    return None


# Units and state classes a meter may have, by what it measures
_METER_KINDS = (
    ({"Wh", "kWh", "MWh"}, {"total", "total_increasing"}),
    ({"W", "kW"}, {"measurement"}),
)


def check_meter(hass: HomeAssistant, entity_id: str) -> str | None:
    """What is wrong with a sensor as the meter of a heat pump, None if it can be used.

    An energy sensor that counts up, or a power sensor, with statistics: what
    it counted comes from the five-minute statistics of the recorder.
    """
    state = hass.states.get(entity_id)
    registered = er.async_get(hass).async_get(entity_id)
    if state is None and registered is None:
        return "meter_missing"
    unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state is not None else None
    state_class = state.attributes.get("state_class") if state is not None else None
    if registered is not None:
        unit = unit or registered.unit_of_measurement
        state_class = state_class or (registered.capabilities or {}).get("state_class")
    kind = next((classes for units, classes in _METER_KINDS if unit in units), None)
    if kind is None:
        return "meter_unit"
    if state_class not in kind:
        return "meter_no_statistics"
    if "recorder" not in hass.config.components:
        return "meter_no_statistics"
    # Imported here: it needs the recorder.
    from homeassistant.components.recorder import is_entity_recorded

    return None if is_entity_recorded(hass, entity_id) else "meter_no_statistics"


def tariff_unique_id(data: Mapping[str, Any], subentry_type: str = SUBENTRY_GAS_TARIFF) -> str:
    """With the type: it has to be unique among all kinds of subentries."""
    return f"{subentry_type}_{data[CONF_VALID_FROM]}"


def check_conversion(data: Mapping[str, Any], units: set[str]) -> dict[str, str]:
    """What is wrong with the way from m³ to kWh of a tariff without a bill."""
    if units == {KWH} or data.get(CONF_BILL):
        return {}
    if CONF_CALORIFIC not in data:
        return {CONF_CALORIFIC: "conversion_missing"}
    if not FACTOR_MIN <= (conversion_factor(data) or 0) <= FACTOR_MAX:
        return {CONF_CALORIFIC: "factor_out_of_range"}
    return {}


@dataclass
class BillAnswer:
    """The bill with its factor as it is stored, or what is wrong with it."""

    stored: dict[str, Any] | None = None
    error: str | None = None
    placeholders: dict[str, str] = field(default_factory=dict)
    check: BillCheck | None = None


async def async_check_bill(
    hass: HomeAssistant,
    coordinator: ViCareExtrasCoordinator,
    entry: ConfigEntry,
    entered: dict[str, Any],
    before: Mapping[str, Any] | None = None,
) -> BillAnswer:
    """Work out the factor of a bill; `before` is the bill the tariff has now.

    The same check for the dialog and the page: everything the costs are
    worked out from, and the factor that applies (CostTracker.factor).
    """
    if not {CONF_BILL_KWH, CONF_BILL_FROM, CONF_BILL_TO} <= entered.keys():
        return BillAnswer(error="bill_incomplete")
    for key in (CONF_BILL_FROM, CONF_BILL_TO):
        entered[key] = cv.date(entered[key]).isoformat()
    bill = read_bill(entered)
    if bill.last < bill.first:
        return BillAnswer(error="bill_period")
    if bill.last >= dt_util.now().date():
        return BillAnswer(error="bill_not_over")
    if before and read_bill(before) == bill:
        # Unchanged: a price can be corrected also when its days are gone.
        return BillAnswer(stored=dict(before))
    # Imported here: it needs the recorder.
    from .cost_tracker import CostTracker, TrackerStopped

    tracker = coordinator.gas or CostTracker(hass, entry, GAS_COSTS, [], None, preview=True)
    if not tracker.readable:
        return BillAnswer(error="gas_diary_unreadable")
    try:
        check = await tracker.async_check_bill(coordinator.data, bill)
    except TrackerStopped:
        return BillAnswer(error="reloaded")
    if check.missing and not check.mixed:
        for other in tracker.current_tariffs:
            if other.bill == bill and other.factor is not None:
                # Another tariff has the same bill: its last factor is as good here.
                return BillAnswer(stored={**entered, CONF_BILL_FACTOR: other.factor}, check=check)
    if check.mixed:
        return BillAnswer(error="bill_mixed_units", check=check)
    if check.missing:
        return BillAnswer(error="bill_days_missing", placeholders={"missing": day_ranges(check.missing)}, check=check)
    placeholders = {"gas": f"{check.quantity:.1f}"}
    if check.factor is None:
        placeholders["factor"] = f"{check.raw_factor:.2f}" if check.raw_factor is not None else "–"
        return BillAnswer(error="bill_factor_out_of_range", placeholders=placeholders, check=check)
    # While the bill ends in the running month, another tariff with it may
    # have settled on a slightly different factor: that one applies.
    return BillAnswer(
        stored={**entered, CONF_BILL_FACTOR: tracker.factor(check)}, placeholders=placeholders, check=check
    )


# ------------------------------------------------------------- which tariffs


@dataclass(frozen=True)
class Span:
    """A tariff and the days it applies to; `bill` is the one it has now."""

    id: str
    first: date
    last: date
    bill: Bill | None


@dataclass
class BillPlan:
    """What storing or deleting a bill changes."""

    # Tariff -> its bill from now on
    changed: dict[str, Bill] = field(default_factory=dict)
    # A tariff that runs on gets a new one from this day, with the same prices
    split: tuple[str, date] | None = None
    # Tariffs that would be left without a way from m³ to kWh
    refused: list[str] = field(default_factory=list)


def spans(tariffs: Sequence[ConfigSubentry], today: date) -> list[Span]:
    """The tariffs with their days; the latest one up to yesterday."""
    starts = [date.fromisoformat(str(t.data[CONF_VALID_FROM])) for t in tariffs]
    out = []
    for i, tariff in enumerate(tariffs):
        last = starts[i + 1] - timedelta(days=1) if i + 1 < len(starts) else max(starts[i], today - timedelta(days=1))
        bill = tariff.data.get(CONF_BILL)
        out.append(Span(tariff.subentry_id, starts[i], last, read_bill(bill) if bill else None))
    return out


def _common(first: date, last: date, bill: Bill) -> int:
    return max(0, (min(last, bill.last) - max(first, bill.first)).days + 1)


def _later(bill: Bill) -> tuple[date, date, float]:
    return bill.last, bill.first, bill.kwh


def best_bill(first: date, last: date, bills: Iterable[Bill], current: Bill | None = None) -> Bill | None:
    """The bill with the most days in common; else the last one before, or the first one after.

    Between equal ones `current` stays, else the later one counts.
    """
    bills = list(bills)
    common = max(
        bills, key=lambda bill: (_common(first, last, bill), bill == current, *_later(bill)), default=None
    )
    if common is not None and _common(first, last, common) > 0:
        return common
    before = [bill for bill in bills if bill.last < first]
    if before:
        return max(before, key=lambda bill: (bill.last, bill == current, bill.first, bill.kwh))
    return min(bills, key=lambda bill: (bill.first, bill != current, bill.last, bill.kwh), default=None)


def plan_bill(tariffs: Sequence[Span], new: Bill | None, replaces: Bill | None = None) -> BillPlan:
    """What happens when `new` is stored, in place of `replaces`, or `replaces` is deleted."""
    known = {span.bill for span in tariffs if span.bill is not None}
    bills = sorted((known - {replaces}) | ({new} if new is not None else set()), key=_later)
    plan = BillPlan()
    for span in tariffs:
        best = best_bill(span.first, span.last, bills, span.bill)
        if span.bill is not None and span.bill == replaces:
            if new is not None:
                plan.changed[span.id] = new  # corrected, it stays with its tariffs
            elif best is None:
                plan.refused.append(span.id)
            else:
                plan.changed[span.id] = best
            continue
        if new is None or span.bill == new:
            continue
        if (
            span.bill is not None
            and span.first < new.first <= span.last
            and _common(span.first, new.first - timedelta(days=1), span.bill) > 0
        ):
            # Its bill is for the time before: that keeps it, the rest goes to a
            # new tariff. Not for the few days a bill reaches into the next tariff.
            length = (new.last - new.first).days + 1
            if best_bill(new.first, span.last, bills, span.bill) == new and 2 * _common(new.first, span.last, new) >= length:
                plan.split = (span.id, new.first)
            continue
        if best != new:
            continue
        common = _common(span.first, span.last, new)
        days, length = (span.last - span.first).days + 1, (new.last - new.first).days + 1
        if span.bill is None and 2 * common < days and 2 * common < length:
            continue  # it shares a few days only
        plan.changed[span.id] = new
    return plan
