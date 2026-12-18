"""Electricity costs: what is only an estimate, and when the total counts. All numbers are invented.

Viessmann's electricity lists stop for days now and then (issue #28), and some
heat pumps report lists that do not add up. None of that may become a cost
that looks measured.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
from typing import Any

import pytest

from custom_components.vicare_extras.coordinator import ExtrasDevice
from custom_components.vicare_extras.cost_kinds import ELECTRICITY_COSTS, GAS_COSTS
from custom_components.vicare_extras.costs import (
    CORE_LIST,
    CORE_SUMMARY,
    LIST,
    OWN,
    RUNNING,
    Measured,
    Quantity,
    daily_quantities,
)
from custom_components.vicare_extras.diary import Device, Diary
from custom_components.vicare_extras.power_check import FROZEN, IMPLAUSIBLE, OK

from .common import feature, num

PREFIX = "heating.power.consumption."
TODAY = date(2025, 12, 10)
NOVEMBER = [date(2025, 11, 1) + timedelta(days=i) for i in range(30)]
STEP = ELECTRICITY_COSTS.steps["kWh"]


def _quantities(measured, months=None, today=TODAY, running=None, careful=True):
    return daily_quantities(measured, months or {}, STEP, today, running, careful=careful)


def _total(quantities) -> float:
    return round(sum(q.value for q in quantities.values()), 3)


def _estimated(quantities) -> int:
    return sum(q.estimated for q in quantities.values())


# ------------------------------------------------------------- days and months


@pytest.mark.parametrize("source", [OWN, CORE_LIST, CORE_SUMMARY])
def test_recorded_days_are_sure_once_the_month_agrees(source: str) -> None:
    days = {day: Measured(9.8, source) for day in NOVEMBER}
    assert _estimated(_quantities(days)) == 30
    assert _estimated(_quantities(days, careful=False)) == 0  # gas
    for month in (300.0, 294.0):
        quantities = _quantities(days, {"2025-11": month})
        assert (_total(quantities), _estimated(quantities)) == (month, 0)
    # The heat pump used more than was recorded: the month counts, and it shows.
    quantities = _quantities(days, {"2025-11": 400.0})
    assert (_total(quantities), _estimated(quantities)) == (400.0, 30)


def test_days_of_viessmanns_list_are_sure() -> None:
    days = {day: Measured(10.0, LIST) for day in NOVEMBER}
    assert _estimated(_quantities(days)) == 0
    today = {TODAY: Measured(1.0, RUNNING)}
    assert _estimated(_quantities(days | today)) == 0


def test_month_below_its_own_days_is_no_value() -> None:
    """The month list stopped on the 4th, the day list went on."""
    days = {day: Measured(10.0, LIST) for day in NOVEMBER[10:]} | {
        day: Measured(9.9, CORE_SUMMARY) for day in NOVEMBER[:10]
    }
    quantities = _quantities(days, {"2025-11": 35.0})
    assert (_total(quantities), _estimated(quantities)) == (299.0, 10)
    # Rounding is no reason to leave it out.
    some = {day: Measured(0.2, LIST) for day in NOVEMBER[-3:]}
    assert len(_quantities(some, {"2025-11": 0.5})) == 30


def test_running_month_fills_only_estimates() -> None:
    days = {date(2025, 12, day): Measured(10.0, LIST) for day in (1, 2, 3, 8, 9)}
    # Nothing left for the days in between: they are not simply 0.
    quantities = _quantities(days, running={"2025-12": (50.0, TODAY - timedelta(days=1))})
    assert [q.estimated for day, q in quantities.items() if day not in days] == [True] * 4
    assert _estimated(_quantities(days, running={"2025-12": (50.0, TODAY)}, careful=False)) == 0


# ----------------------------------------------------------------- diary


def _at(day: date, hour: int = 12) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)


def _list(circuit: str, polled: date, **lists: list[float]) -> dict[str, Any]:
    return feature(
        f"{PREFIX}{circuit}",
        {name: {"type": "array", "value": values, "unit": "kilowattHour"} for name, values in lists.items()},
        timestamp=_at(polled).isoformat(),
    )


def _summary(circuit: str, day: date, value: float) -> dict[str, Any]:
    return feature(
        f"{PREFIX}summary.{circuit}", {"currentDay": num(value, "kilowattHour")}, timestamp=_at(day).isoformat()
    )


def _snapshot(polled: date, *features: dict[str, Any], **status: str) -> ExtrasDevice:
    """`status` of the day list of heating, with `today` for its index 0."""
    device = ExtrasDevice("gw_dev", "E3 Vitocal", {f["feature"]: f for f in features}, _at(polled).replace(tzinfo=None))
    for circuit in ("heating", "dhw", "total"):
        for period in ("day", "month", "year"):
            device.array_status[(PREFIX + circuit, period)] = OK
    if "day" in status:
        device.array_status[(f"{PREFIX}heating", "day")] = status["day"]
    if "today" in status:
        device.array_status[(f"{PREFIX}heating", "day[0]")] = status["today"]
    return device


def _heating(diary: Diary):
    return diary.devices["gw_dev"].circuits["heating"]


def test_value_of_today_may_be_too_low() -> None:
    lists = _list("heating", TODAY, day=[0.4, 10.0, 11.0])
    hot_water = _list("dhw", TODAY, day=[1.0, 3.0, 3.0])
    diary = Diary(ELECTRICITY_COSTS)
    diary.read(_snapshot(TODAY, lists, hot_water), TODAY)
    assert _heating(diary).measured(TODAY)[TODAY] == Measured(0.4, RUNNING)
    # The running value stands still while the closed days are right.
    diary.read(_snapshot(TODAY, lists, hot_water, today=IMPLAUSIBLE), TODAY)
    assert _heating(diary).measured(TODAY)[TODAY] == Measured(0.4, RUNNING, complete=False)
    saved = json.loads(json.dumps(diary.dump()))
    assert Diary.load(saved, ELECTRICITY_COSTS).devices == diary.devices
    # The list stopped: the summary is better than nothing, but not sure.
    diary.read(_snapshot(TODAY, lists, hot_water, _summary("heating", TODAY, 6.0), day=FROZEN), TODAY)
    assert _heating(diary).measured(TODAY)[TODAY] == Measured(6.0, RUNNING, complete=False)
    diary.read(_snapshot(TODAY, lists, hot_water), TODAY)
    assert "doubtful" not in diary.dump()["devices"]["gw_dev"]["circuits"]["heating"]


def test_gas_diary_never_has_the_new_field() -> None:
    diary = Diary(GAS_COSTS)
    summary = feature(
        "heating.gas.consumption.summary.heating", {"currentDay": num(6.0, "cubicMeter")},
        timestamp=_at(TODAY).isoformat(),
    )
    diary.read(ExtrasDevice("gw_dev", "Vitodens", {summary["feature"]: summary}, _at(TODAY).replace(tzinfo=None)), TODAY)
    assert diary.devices["gw_dev"].circuits["heating"].measured(TODAY)[TODAY] == Measured(6.0, RUNNING)
    stored = json.dumps(diary.dump())
    for key in ("doubtful", "doubted", "unsure", "listed_on", "unchecked", "total_for_good"):
        assert f'"{key}"' not in stored, key


def test_running_month_counts_up_to_the_day_it_last_changed() -> None:
    diary = Diary(ELECTRICITY_COSTS)
    days = [TODAY + timedelta(days=i) for i in range(4)]
    for day, value in zip(days, (90.0, 99.0, 99.0, 99.0), strict=True):
        diary.read(_snapshot(day, _list("heating", day, month=[value, 300.0])), day)
    assert _heating(diary).running_months == {"2025-12": (99.0, days[1])}
    gas = Diary(GAS_COSTS)
    for day in days[:2]:
        item = _list("heating", day, month=[9.0, 30.0])
        item["feature"] = "heating.gas.consumption.heating"
        item["properties"]["month"]["unit"] = "cubicMeter"
        snapshot = ExtrasDevice("gw_dev", "Vitodens", {item["feature"]: item}, _at(day).replace(tzinfo=None))
        snapshot.array_status[(item["feature"], "month")] = OK
        gas.read(snapshot, day)
    assert _heating(gas).running_months == {"2025-12": (9.0, days[1])}


# ------------------------------------------------------- when the total counts

SPLIT = (_list("heating", TODAY, day=[1.0]), _list("dhw", TODAY, day=[1.0]), _list("total", TODAY, day=[2.0]))


@pytest.mark.parametrize(
    ("features", "expected"),
    [
        (SPLIT, False),
        (SPLIT[2:], True),  # older gas boilers: nothing but the total
        (SPLIT[1:], True),  # hot water and a total: the total counts
        (SPLIT[1:2], False),  # hot water only, no total: nothing more to count
        ((*SPLIT, _list("cooling", TODAY, day=[0.0, 0.0])), False),
        ((*SPLIT, _list("cooling", TODAY, day=[0.0, 0.0], month=[0.1, 0.0])), True),
        ((*SPLIT, feature(f"{PREFIX}summary.cooling", {"currentYear": num(0)})), False),
        ((*SPLIT, feature(f"{PREFIX}summary.cooling", {"currentYear": num(0), "lastYear": num(80)})), True),
        ((_summary("heating", TODAY, 1.0), _summary("dhw", TODAY, 1.0)), False),
    ],
)
def test_total_counts_with_cooling_or_without_a_split(features, expected: bool) -> None:
    by_name = {f["feature"]: f for f in features}
    assert ELECTRICITY_COSTS.needs_total(by_name) is expected
    # Cooling is gone from Viessmann's values after two years, its cost is not: it counts for good.
    assert ELECTRICITY_COSTS.total_for_good(by_name) is (expected and "cooling" in json.dumps(features))


def test_unit_is_always_kwh() -> None:
    assert ELECTRICITY_COSTS.unit({f["feature"]: f for f in SPLIT}) == "kWh"
    assert ELECTRICITY_COSTS.unit({}) is None
    # An older heat pump: only the power of the compressor.
    other = feature("heating.compressors.0.power.consumption.heating.week", {"value": num(6.3, "kilowattHour")})
    assert ELECTRICITY_COSTS.unit({other["feature"]: other}) is None


# ------------------------------------------------------- lists that do not add up


def _device(total: float, **kw: Any) -> Device:
    device = Device("E3 Vitocal", "kWh", **kw)
    for name, value in (("heating", 10.0), ("dhw", 3.0), ("total", total)):
        device.circuit(name).days = {TODAY: Measured(value, LIST)}
        device.circuit(name).months = {"2025-11": value * 30}
    return device


@pytest.mark.parametrize(
    ("total", "uses_total", "expected"),
    [(13.0, False, False), (13.1, False, False), (14.0, False, True), (12.0, False, True),
     # With cooling there is more to the total, but never less.
     (14.0, True, False), (12.0, True, True)],
)
def test_contradictions(total: float, uses_total: bool, expected: bool) -> None:
    device = _device(total, uses_total=uses_total)
    assert device.contradictions() == (({TODAY}, {"2025-11"}) if expected else (set(), set()))


def test_contradicting_values_are_estimates() -> None:
    device = _device(16.0)
    listed, other = date(2025, 11, 30), date(2025, 11, 5)
    device.circuit("heating").days[listed] = Measured(10.0, LIST)
    quantities = {"heating": _quantities(device.circuit("heating").days, {"2025-11": 300.0})}
    quantities["heating"] = {day: type(q)(q.value) for day, q in quantities["heating"].items()}
    device.mark_contradictions(quantities)
    heating = quantities["heating"]
    # The day list contradicts itself today, the month list for all of November;
    # what the day list says about the 30th does not depend on that.
    assert (heating[TODAY].estimated, heating[other].estimated, heating[listed].estimated) == (True, True, False)


def test_nothing_to_compare() -> None:
    device = Device("E3 Vitocal", "kWh")
    device.circuit("dhw").days = {TODAY: Measured(3.0, LIST)}
    device.circuit("total").days = {TODAY: Measured(9.0, LIST)}
    assert device.contradictions() == (set(), set())


# ------------------------------------------------- a total that vouches for zeros


def _zero_heating(polled: date, total_day: date, total_month: float) -> ExtrasDevice:
    """Heating lists of only 0, not seen moving; hot water; a running total list."""
    zeros = _list("heating", polled, day=[0.0] * 8, month=[0.0] * 13, year=[0.0, 0.0])
    hot_water = _list("dhw", polled, day=[1.0] + [3.0] * 7, month=[30.0] * 13, year=[300.0, 300.0])
    total = _list("total", total_day, day=[1.0] + [3.0] * 7, month=[30.0, total_month] + [30.0] * 11, year=[300.0, 300.0])
    device = _snapshot(polled, zeros, hot_water, total)
    for period in ("day", "month", "year"):
        device.array_status[(f"{PREFIX}heating", period)] = "unverified"
    return device


def test_a_total_of_another_day_vouches_for_nothing() -> None:
    """A total list that kept yesterday's date may still be called running."""
    diary = Diary(ELECTRICITY_COSTS)
    diary.read(_zero_heating(TODAY, TODAY - timedelta(days=1), 30.0), TODAY)
    assert not [m for m in _heating(diary).days.values() if m.source == LIST]
    # The other way: of today, it does.
    diary.read(_zero_heating(TODAY, TODAY, 30.0), TODAY)
    assert {m.source for m in _heating(diary).days.values()} == {LIST}


def test_a_month_of_zeros_needs_the_month_of_the_total() -> None:
    """The days add up, the months do not: November had heating, the total says so."""
    for total_month, unsure in ((130.0, True), (30.0, False)):
        # The other way, a total month that agrees vouches for it.
        diary = Diary(ELECTRICITY_COSTS)
        diary.devices["gw_dev"] = Device("E3 Vitocal", "kWh")
        heating = diary.devices["gw_dev"].circuit("heating")
        heating.months["2025-11"] = 100.0
        heating.unsure = {"2025-11"}
        diary.read(_zero_heating(TODAY, TODAY, total_month), TODAY)
        assert ("2025-11" in heating.unsure) is unsure, total_month


def test_listed_zeros_next_to_recorded_days() -> None:
    """26 listed days of 12, three listed zeros of a list that lost them, one recorded day of 12;
    November closed at 360. The rest belongs on the zeros, not on the recorded day."""
    days = {day: Measured(12.0, LIST) for day in NOVEMBER[:26]}
    days |= {day: Measured(0.0, LIST) for day in NOVEMBER[26:29]}
    days[NOVEMBER[29]] = Measured(12.0, OWN)
    quantities = _quantities(days, {"2025-11": 360.0})
    assert [(q.value, q.estimated) for day, q in quantities.items() if day in NOVEMBER[26:29]] == [(12.0, True)] * 3
    assert quantities[NOVEMBER[29]].value == 12.0
    assert not [day for day in NOVEMBER[:26] if quantities[day].estimated]
    assert _total(quantities) == 360.0
    # Gas as before: its own days count like the list, and a 0 stays.
    gas = _quantities(days, {"2025-11": 360.0}, careful=False)
    assert (gas[NOVEMBER[26]], gas[NOVEMBER[29]]) == (Quantity(0.0, False), Quantity(12.0, False))


def test_a_month_that_is_no_proof_leaves_listed_days_sure() -> None:
    """November was read while its month list was not seen running: no proof of its days.
    What the running day list showed stays sure all the same."""
    days = {day: Measured(10.0, LIST) for day in NOVEMBER[:20]} | {day: Measured(10.0, OWN) for day in NOVEMBER[20:]}
    quantities = daily_quantities(days, {"2025-11": 300.0}, STEP, TODAY, careful=True, unsure={"2025-11"})
    assert [day for day, q in quantities.items() if q.estimated] == NOVEMBER[20:]
