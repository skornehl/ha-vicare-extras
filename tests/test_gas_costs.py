"""Gas costs: tariffs, months and days put together. All numbers are invented."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.vicare_extras.cost_kinds import GAS_COSTS
from custom_components.vicare_extras.costs import (
    CORE_LIST,
    CORE_SUMMARY,
    KWH,
    LIST,
    M3,
    OWN,
    RUNNING,
    Bill,
    Measured,
    Quantity,
    Tariff,
    check_bill,
    check_month,
    daily_costs,
    daily_quantities,
    daily_use,
    fill_years,
    read_tariff,
    season_label,
    summarize,
    tariff_on,
    used_range,
)

# 11.25 x 0.96 = 10.8 and 11.5 x 0.96 = 11.04 kWh/m³; 0.40 and 0.50 EUR per day
TARIFF_A = {"valid_from": "2025-01-01", "calorific_value": 11.25, "z_number": 0.96, "price": 0.1, "standing_charge": 146}
TARIFF_B = {"valid_from": "2025-11-16", "calorific_value": 11.5, "z_number": 0.96, "price": 0.12, "standing_charge": 182.5}
A, B = read_tariff(TARIFF_A), read_tariff(TARIFF_B)
TODAY = date(2026, 1, 10)
M3_STEP, KWH_STEP = GAS_COSTS.steps[M3], GAS_COSTS.steps[KWH]


def day(month: int, number: int, year: int = 2025) -> date:
    return date(year, month, number)


def days(first: date, values: list[float], source: str = LIST) -> dict[date, Measured]:
    return {first + timedelta(days=i): Measured(v, source) for i, v in enumerate(values)}


def month_of(measured, month_value: float | None, label: str = "2025-11", step: float = M3_STEP):
    months = {} if month_value is None else {label: month_value}
    return daily_quantities(measured, months, step, TODAY)


def cost(quantities, tariffs=(A, B), label: str = "2025-11"):
    return summarize(daily_costs(quantities, {}, None, M3, list(tariffs)), TODAY).month[label]


def total(quantities) -> float:
    return round(sum(q.value for q in quantities.values()), 3)


def estimated(quantities) -> int:
    return sum(q.estimated for q in quantities.values())


# ------------------------------------------------- tariff change within a month

NOVEMBER = days(day(11, 1), [3.0] * 15 + [5.0] * 15)


def test_all_days_known() -> None:
    result = cost(month_of(NOVEMBER, 120.0))
    assert result.cost == pytest.approx(161.46)
    assert result.energy == pytest.approx(48.6 + 99.36)
    assert result.standing == pytest.approx(6.0 + 7.5)
    assert (result.quantity, round(result.kwh)) == (120, 486 + 828)
    assert (result.days, result.estimated_days, result.missing_days) == (30, 0, 0)
    assert not result.estimated


def test_only_the_month_is_known() -> None:
    result = cost(month_of({}, 120.0))
    assert round(result.cost, 2) == 157.79
    assert (result.estimated_days, result.missing_days) == (30, 0)


def test_some_days_are_missing() -> None:
    known = {d: v for d, v in NOVEMBER.items() if not 13 <= d.day <= 18}
    quantities = month_of(known, 120.0)
    assert {quantities[day(11, d)].value for d in range(13, 19)} == {4.0}
    assert estimated(quantities) == 6
    assert round(cost(quantities).cost, 2) == 160.73


# -------------------------------------------------------------- year and prices


def _year_2025() -> dict[date, Quantity]:
    """1105 m³ until 15 Nov, 295 m³ after."""
    out = {}
    current = day(1, 1)
    while current.year == 2025:
        out[current] = Quantity(1105 / 319 if current < day(11, 16) else 295 / 46)
        current += timedelta(days=1)
    return out


def test_year_like_on_the_bill() -> None:
    costs = daily_costs(_year_2025(), {}, None, M3, [A, B])
    year = summarize(costs, TODAY).year["2025"]
    # The bill says 1734.84: it rounds to whole kWh.
    assert round(year.cost, 2) == 1734.82
    assert round(year.quantity, 6) == 1400
    assert (year.days, year.missing_days) == (365, 0)
    first = [c for d, c in costs.items() if d < day(11, 16)]
    assert round(sum(c.energy for c in first), 2) == 1193.40
    assert round(sum(c.standing for c in first), 2) == 127.60


@pytest.mark.parametrize(
    ("on", "start", "label"),
    [
        (day(6, 30), 7, "2024/25"),
        (day(7, 1), 7, "2025/26"),
        (day(12, 31), 7, "2025/26"),
        (day(1, 1, 2026), 7, "2025/26"),
        (day(2, 28), 3, "2024/25"),
        (day(12, 1), 12, "2025/26"),
        (day(7, 1, 1999), 7, "1999/00"),
    ],
)
def test_heating_season_of_a_day(on: date, start: int, label: str) -> None:
    assert season_label(on, start) == label


def test_heating_season_goes_over_the_turn_of_the_year() -> None:
    """Known are all days of 2025 and the first nine of 2026; it is 10 January."""
    quantities = _year_2025() | {day(1, n, 2026): Quantity(5.0) for n in range(1, 10)}
    costs = daily_costs(quantities, {}, None, M3, [A, B])
    periods = summarize(costs, TODAY, 7)
    assert list(periods.season) == ["2024/25", "2025/26"]
    before, running = periods.season.values()
    # January to June are known, July to December 2024 are not.
    assert (before.days, before.missing_days) == (181, 184)
    assert (running.days, running.missing_days) == (184 + 9, 0)
    assert before.cost + running.cost == pytest.approx(sum(c.total for c in costs.values()))
    assert running.cost == pytest.approx(sum(c.total for d, c in costs.items() if d >= day(7, 1)))


def test_heating_season_has_the_leap_day() -> None:
    costs = daily_costs({day(7, 1, 2023): Quantity(1.0)}, {}, None, M3, [read_tariff({**TARIFF_A, "valid_from": "2023-01-01"})])
    assert summarize(costs, TODAY, 7).season["2023/24"].missing_days == 365
    assert summarize(costs, TODAY, 3).season["2023/24"].missing_days == 365  # to 29 February
    assert summarize(costs, TODAY, 2).season["2023/24"].missing_days == 364


def test_no_heating_season_unless_asked_for() -> None:
    periods = summarize(daily_costs(_year_2025(), {}, None, M3, [A, B]), TODAY)
    assert periods.season == {} and periods.year["2025"].missing_days == 0


def test_a_corrected_price_changes_costs_but_no_quantity() -> None:
    cheaper = read_tariff({**TARIFF_B, "price": 0.11})
    before = summarize(daily_costs(_year_2025(), {}, None, M3, [A, B]), TODAY)
    after = summarize(daily_costs(_year_2025(), {}, None, M3, [A, cheaper]), TODAY)
    assert round(after.year["2025"].cost, 2) == 1702.25
    assert after.year["2025"].quantity == before.year["2025"].quantity
    assert after.month["2025-10"] == before.month["2025-10"]
    assert round(cost(month_of(NOVEMBER, 120.0), (A, cheaper)).cost, 2) == 153.18


def test_days_without_a_tariff_have_no_cost() -> None:
    costs = daily_costs(_year_2025(), {}, None, M3, [B])
    assert min(costs) == day(11, 16)
    year = summarize(costs, TODAY).year["2025"]
    assert (year.days, year.missing_days) == (46, 319)
    assert daily_costs(_year_2025(), {}, None, M3, []) == {}


def test_tariff_on() -> None:
    assert tariff_on([A, B], day(12, 31, 2024)) is None
    assert tariff_on([A, B], day(1, 1)) is A
    assert tariff_on([A, B], day(11, 15)) is A
    assert tariff_on([A, B], day(11, 16)) is B
    assert tariff_on([A, B], day(1, 1, 2099)) is B


def test_standing_charge_follows_the_length_of_the_year() -> None:
    """2024 is a leap year: 366 days share the same charge."""
    tariff = Tariff(day(1, 1, 2024), 0.1, 11.0, 366.0)
    new_year = days(day(12, 30, 2024), [1.0] * 4)
    costs = daily_costs(month_of(new_year, None), {}, None, M3, [tariff])
    assert [round(c.standing, 6) for c in costs.values()] == [1.0, 1.0, round(366 / 365, 6), round(366 / 365, 6)]
    leap_year = {day(1, 1, 2024) + timedelta(days=i): Quantity(0.0) for i in range(366)}
    whole = summarize(daily_costs(leap_year, {}, None, M3, [tariff]), TODAY).year["2024"]
    assert (round(whole.standing, 6), whole.days, whole.missing_days) == (366.0, 366, 0)


def test_factor_without_a_state_number() -> None:
    tariff = read_tariff({"valid_from": "2025-01-01", "calorific_value": 10.8, "price": 0.1})
    assert (tariff.factor, tariff.standing_charge) == (10.8, 0.0)


def test_device_in_kwh_needs_no_factor() -> None:
    tariff = read_tariff({"valid_from": "2025-01-01", "price": 0.1})
    quantities = {day(11, 1): Quantity(50.0)}
    assert daily_costs(quantities, {}, None, KWH, [tariff])[day(11, 1)].energy == pytest.approx(5.0)
    # The factor of a tariff is not applied to kWh either.
    assert daily_costs(quantities, {}, None, KWH, [A])[day(11, 1)].energy == pytest.approx(5.0)
    # Without a factor the cost of m³ is unknown, not 0.
    assert daily_costs(quantities, {}, None, M3, [tariff]) == {}


# --------------------------------------------------------- days against the month


def test_jump_back_after_a_gap() -> None:
    """1-4 April are missing, the 5th was rejected (cost_tracker.core_days), then 2 m³ a day."""
    quantities = month_of(days(day(4, 6), [2.0] * 25, CORE_LIST), 58.0, "2025-04")
    assert total(quantities) == 58
    assert [round(quantities[day(4, d)].value, 6) for d in range(1, 6)] == [1.6] * 5
    assert estimated(quantities) == 5


@pytest.mark.parametrize(
    ("label", "values", "month", "expected", "marked"),
    [
        ("2025-11", [117.6 / 30] * 30, 120.0, 120.0, 0),  # a little low, 2 %
        ("2025-06", [0.6] * 30, 20.0, 20.0, 0),  # small month, 10 % but only 2 m³
        ("2025-06", [0.5] * 30, 20.0, 20.0, 30),  # small month, 25 % and 5 m³
        ("2025-05", [206 / 31] * 31, 200.0, 200.0, 0),  # a little high
        ("2025-06", [0.0] * 30, 1.5, 1.5, 0),  # nothing to scale
        ("2025-11", [5.0] * 30, 0.0, 150.0, 0),  # the list was reset
    ],
)
def test_days_of_the_core_follow_the_month(label, values, month, expected, marked) -> None:
    first = date.fromisoformat(f"{label}-01")
    quantities = month_of(days(first, values, CORE_LIST), month, label)
    assert total(quantities) == expected
    assert estimated(quantities) == marked


def test_kwh_devices_have_a_wider_limit() -> None:
    """1 kWh per day, because older devices report whole kWh."""
    values = days(day(6, 1), [6.0] * 30, CORE_LIST)
    assert estimated(month_of(values, 205.0, "2025-06", KWH_STEP)) == 0
    assert estimated(month_of(values, 215.0, "2025-06", KWH_STEP)) == 30


def test_days_of_viessmann_are_never_scaled() -> None:
    quantities = month_of(days(day(11, 1), [3.0] * 30), 120.0)
    assert (total(quantities), estimated(quantities)) == (90, 0)
    # Next to them only the days of the core are.
    mixed = days(day(11, 1), [4.0] * 20, OWN) | days(day(11, 21), [3.8] * 10, CORE_SUMMARY)
    quantities = month_of(mixed, 120.0)
    assert total(quantities) == 120
    assert quantities[day(11, 1)] == Quantity(4.0)
    assert quantities[day(11, 30)].value == pytest.approx(4.0)


def test_missing_days_never_get_less_than_measured() -> None:
    measured = {
        day(11, 1): Measured(9.0, RUNNING, complete=False),
        **days(day(11, 4), [4.0] * 27),
    }
    quantities = month_of(measured, 120.0)
    assert [quantities[day(11, d)].value for d in (1, 2, 3)] == [9.0, 1.5, 1.5]
    # Even when the month has no gas left for them.
    quantities = month_of(measured, 100.0)
    assert [quantities[day(11, d)].value for d in (1, 2, 3)] == [9.0, 0.0, 0.0]


def test_day_without_gas_is_no_estimate() -> None:
    """The days add up to the month: nothing is left for the others, as for heating in summer."""
    quantities = month_of(days(day(6, 11), [0.5] * 20), 10.0, "2025-06")
    assert quantities[day(6, 1)] == Quantity(0.0, False)
    assert estimated(quantities) == 0


def test_without_a_month_only_measured_days_count() -> None:
    measured = {**days(day(11, 2), [4.0, 5.0]), day(11, 4): Measured(1.0, CORE_LIST, complete=False)}
    quantities = month_of(measured, None)
    assert list(quantities) == [day(11, 2), day(11, 3), day(11, 4)]
    assert [q.estimated for q in quantities.values()] == [False, False, True]
    result = cost(quantities)
    assert (result.days, result.missing_days, result.estimated_days) == (3, 27, 1)


def test_running_month() -> None:
    """The month value only fills the days before the diary; it may lag behind the days."""
    today = day(11, 10)
    measured = days(day(11, 4), [5.0] * 6) | {today: Measured(1.0, RUNNING)}
    quantities = daily_quantities(measured, {}, M3_STEP, today, {"2025-11": (43.0, today)})
    assert [quantities[day(11, d)].value for d in (1, 2, 3)] == [4.0, 4.0, 4.0]
    assert quantities[today] == Quantity(1.0)
    assert max(quantities) == today
    # No day is missing: a month value that is behind changes nothing.
    measured |= days(day(11, 1), [4.0] * 3, CORE_LIST)
    quantities = daily_quantities(measured, {}, M3_STEP, today, {"2025-11": (20.0, today)})
    assert (total(quantities), estimated(quantities)) == (43, 0)
    # Nothing known of today yet: today is not filled.
    del measured[today]
    assert max(daily_quantities(measured, {}, M3_STEP, today, {"2025-11": (60.0, today)})) == day(11, 9)
    # A day from the future (the clock was wrong) is ignored.
    measured[day(11, 12)] = Measured(5.0, LIST)
    assert max(daily_quantities(measured, {}, M3_STEP, today)) == day(11, 9)


def test_month_that_just_ended() -> None:
    """Its running value counts until the closed one is there, but scales nothing."""
    measured = days(day(11, 11), [4.0] * 20, CORE_LIST)
    december = day(12, 1)
    quantities = daily_quantities(measured, {}, M3_STEP, december, {"2025-11": (110.0, day(11, 30))})
    assert (total(quantities), estimated(quantities), max(quantities)) == (110, 10, day(11, 30))
    measured |= days(day(11, 1), [4.0] * 10, CORE_LIST)
    assert total(daily_quantities(measured, {}, M3_STEP, december, {"2025-11": (60.0, day(11, 30))})) == 120
    assert total(daily_quantities(measured, {"2025-11": 121.0}, M3_STEP, december, {"2025-11": (60.0, day(11, 30))})) == 121


def test_running_month_says_nothing_about_later_days() -> None:
    """Last seen on the 10th with 40 m³, then offline until December."""
    measured = days(day(11, 9), [4.0] * 2)
    quantities = daily_quantities(measured, {}, M3_STEP, day(12, 1), {"2025-11": (40.0, day(11, 10))})
    assert (total(quantities), estimated(quantities), max(quantities)) == (40, 8, day(11, 10))
    measured |= days(day(11, 29), [6.0] * 2)
    quantities = daily_quantities(measured, {}, M3_STEP, day(12, 1), {"2025-11": (40.0, day(11, 10))})
    assert (total(quantities), len(quantities)) == (52, 12)


def test_months_after_today_are_ignored() -> None:
    assert daily_quantities({}, {"2025-12": 90.0}, M3_STEP, day(11, 10)) == {}


# --------------------------------------------------------------- entered months


def entered(measured, value: float, label: str, months: dict[str, float] | None = None):
    return daily_quantities(measured, months or {}, M3_STEP, TODAY, imported={label: value})


def test_entered_month_with_a_tariff_change_in_a_leap_year() -> None:
    """Nothing but the month is known, the price changes on 8 February 2024."""
    old = Tariff(day(7, 1, 2023), 0.10, 10.0, 366.0)
    new = Tariff(day(2, 8, 2024), 0.12, 11.0, 732.0)
    quantities = entered({}, 116.0, "2024-02")
    assert (len(quantities), {q.value for q in quantities.values()}) == (29, {4.0})
    costs = daily_costs(quantities, {}, None, M3, [old, new])
    assert costs[day(2, 7, 2024)].total == pytest.approx(4 * 10 * 0.10 + 1)
    assert costs[day(2, 8, 2024)].total == pytest.approx(4 * 11 * 0.12 + 2)
    month = summarize(costs, TODAY).month["2024-02"]
    assert month.cost == pytest.approx(7 * (4.0 + 1) + 22 * (5.28 + 2))
    assert (month.quantity, month.estimated_days, month.missing_days) == (116, 29, 0)


def test_entered_month_fills_only_what_was_not_measured() -> None:
    """The 17th began late with 1.5 m³, the 18th to 31st have 4.5 m³ each."""
    measured = {day(3, 17): Measured(1.5, CORE_LIST, complete=False), **days(day(3, 18), [4.5] * 14, CORE_LIST)}
    quantities = entered(measured, 180.0, "2025-03")
    assert total(quantities) == 180
    assert {round(quantities[day(3, d)].value, 2) for d in range(1, 18)} == {6.88}
    assert quantities[day(3, 18)] == Quantity(4.5)
    assert estimated(quantities) == 17


@pytest.mark.parametrize(
    ("daily", "label", "value", "expected", "difference", "differs"),
    [
        (0.6, "2025-06", 20.0, 20.0, 2.0, False),  # within the limits: like Viessmann's month
        (0.5, "2025-06", 20.0, 15.0, 5.0, True),  # the days win
        (5.0, "2025-05", 230.0, 155.0, 75.0, True),  # a month in the wrong row
        (5.0, "2025-05", 0.0, 155.0, -155.0, True),
    ],
)
def test_measured_days_win_against_an_entered_month(daily, label, value, expected, difference, differs) -> None:
    first = date.fromisoformat(f"{label}-01")
    measured = days(first, [daily] * (30 if label.endswith("06") else 31), CORE_LIST)
    quantities = entered(measured, value, label)
    assert (total(quantities), estimated(quantities)) == (expected, 0)
    answer = check_month(measured, label, value, None, M3_STEP)
    assert (answer["use"], answer["difference"], answer["differs"]) == ("not_needed", difference, differs)


def test_entered_month_is_the_second_choice() -> None:
    """Viessmann's month counts first; what it showed while the month ran counts last."""
    assert total(entered({}, 100.0, "2025-11", {"2025-11": 120.0})) == 120
    running = {"2025-11": (60.0, day(11, 15))}
    assert total(daily_quantities({}, {}, M3_STEP, TODAY, running, {"2025-11": 100.0})) == 100


def test_entered_month_counts_where_the_list_was_reset() -> None:
    """Viessmann says 0, but there was gas on some days: that is no value, the entered month is."""
    some = days(day(11, 21), [4.0] * 10)
    quantities = entered(some, 100.0, "2025-11", {"2025-11": 0.0})
    assert (total(quantities), len(quantities), estimated(quantities)) == (100, 30, 20)
    answer = check_month(some, "2025-11", 100.0, 0.0, M3_STEP)
    assert (answer["use"], answer["viessmann"], answer["differs"]) == ("missing_days", None, False)
    # Without an entered one only the days count, and without any gas the 0 does.
    assert total(month_of(some, 0.0)) == 40
    assert len(month_of(some, 0.0)) == 10
    assert total(entered({}, 100.0, "2025-11", {"2025-11": 0.0})) == 0


def test_incomplete_days_count_in_the_check() -> None:
    """They measured at least that much; so the month is too low already."""
    measured = {
        day(11, 1): Measured(30.0, CORE_LIST, complete=False),
        **days(day(11, 21), [4.0] * 10),
    }
    answer = check_month(measured, "2025-11", 50.0, None, M3_STEP)
    assert (answer["measured_days"], answer["measured"]) == (10, 70)
    assert (answer["use"], answer["difference"], answer["differs"]) == ("missing_days", -20, True)
    assert check_month(measured, "2025-11", 80.0, None, M3_STEP)["difference"] is None


def test_check_of_an_entered_month() -> None:
    assert check_month({}, "2025-11", 100.0, None, M3_STEP) == {
        "value": 100.0, "use": "whole_month", "measured_days": 0, "measured": 0,
        "viessmann": None, "difference": None, "differs": False,
    }
    some = days(day(11, 21), [4.0] * 10)
    answer = check_month(some, "2025-11", 100.0, None, M3_STEP)
    assert (answer["use"], answer["measured_days"], answer["measured"]) == ("missing_days", 10, 40)
    assert (answer["difference"], answer["differs"]) == (None, False)
    # Ten days already have more than the whole month.
    answer = check_month(some, "2025-11", 30.0, None, M3_STEP)
    assert (answer["use"], answer["difference"], answer["differs"]) == ("missing_days", -10, True)
    answer = check_month(some, "2025-11", 100.0, 120.0, M3_STEP)
    assert (answer["use"], answer["difference"], answer["differs"]) == ("not_needed", -20, True)
    assert check_month(some, "2025-11", 119.0, 120.0, M3_STEP)["differs"] is False


# --------------------------------------------------------------- which value counts


@pytest.mark.parametrize(
    ("new", "old", "wins"),
    [
        (Measured(2, CORE_LIST), None, True),
        (Measured(2, LIST), Measured(3, CORE_LIST), True),
        (Measured(2, CORE_LIST), Measured(3, LIST), False),
        (Measured(2, CORE_SUMMARY), Measured(3, CORE_LIST), False),
        (Measured(2, LIST), Measured(3, LIST), True),  # corrected by Viessmann
        (Measured(2, CORE_SUMMARY), Measured(3, CORE_LIST, False), True),
        (Measured(9, LIST, False), Measured(3, CORE_SUMMARY), False),
        (Measured(4, RUNNING, False), Measured(3, CORE_LIST, False), True),
        (Measured(2, CORE_LIST, False), Measured(3, RUNNING, False), False),
        (Measured(3, CORE_LIST, False), Measured(3, CORE_LIST), True),  # the sensor stood still after it
    ],
)
def test_one_source_per_day(new, old, wins) -> None:
    assert new.beats(old) is wins


# ------------------------------------------------------------ factor from the bill

BILL = Bill(12155.0, day(1, 1), day(11, 15))
ALWAYS = (day(1, 1, 2000), day(1, 1, 2030))


def _gas_of(quantities, **kw):
    return daily_use(quantities, {}, None, **kw)


def test_factor_from_the_bill() -> None:
    """12,155 kWh for 1105 m³: 11 kWh per m³, and the energy cost is that of the bill."""
    check = check_bill(BILL, [(_gas_of(_year_2025()), ALWAYS, M3)])
    assert check.factor == pytest.approx(11.0)
    assert (check.days, check.estimated_days, check.missing, check.mixed) == (319, 0, [], False)
    tariff = Tariff(day(1, 1), 0.10, check.factor, 146.0, BILL)
    costs = daily_costs(_year_2025(), {}, None, M3, [tariff])
    billed = [c for d, c in costs.items() if BILL.first <= d <= BILL.last]
    assert sum(c.kwh for c in billed) == pytest.approx(12155)
    assert round(sum(c.total for c in billed), 2) == 1343.10


def test_bill_without_all_the_gas_has_no_factor() -> None:
    quantities = {d: q for d, q in _year_2025().items() if d not in (day(3, 1), day(3, 2), day(7, 4))}
    check = check_bill(BILL, [(_gas_of(quantities), ALWAYS, M3)])
    assert check.missing == [day(3, 1), day(3, 2), day(7, 4)]
    assert (check.factor, check.raw_factor) == (None, None)
    # A day with heating but no hot water is missing something as well.
    gas = daily_use(_year_2025(), {day(1, 1): Quantity(1.0)}, None)
    assert len(check_bill(BILL, [(gas, ALWAYS, M3)]).missing) == 318
    assert check_bill(BILL, []).missing[0] == day(1, 1)


def test_estimated_days_are_good_enough_for_a_bill() -> None:
    """A billing year from 12 May to 11 May, known only from entered months."""
    months = {f"{y}-{m:02d}": 310.0 for y, m in [(2023, n) for n in range(5, 13)] + [(2024, n) for n in range(1, 6)]}
    quantities = daily_quantities({}, {}, M3_STEP, TODAY, imported=months)
    bill = Bill(40000.0, day(5, 12, 2023), day(5, 11, 2024))
    check = check_bill(bill, [(_gas_of(quantities), ALWAYS, M3)])
    assert (check.days, check.estimated_days) == (366, 366)
    # 20 of 31 days of the first May, 11 of 31 of the second one
    assert check.quantity == pytest.approx(310 * (20 / 31 + 11 + 11 / 31))
    assert check.factor == pytest.approx(40000 / 3720)


@pytest.mark.parametrize(("kwh", "raw"), [(4000.0, 3.62), (30000.0, 27.15)])
def test_factor_that_no_gas_has(kwh, raw) -> None:
    check = check_bill(Bill(kwh, BILL.first, BILL.last), [(_gas_of(_year_2025()), ALWAYS, M3)])
    assert (round(check.raw_factor, 2), check.factor) == (raw, None)
    none = {d: Quantity(0.0) for d in _year_2025()}
    assert check_bill(BILL, [(_gas_of(none), ALWAYS, M3)]).factor is None


def test_bill_over_the_change_of_a_boiler() -> None:
    """Both burned gas of the same meter. It does not matter which one, also while both are there."""
    old = {d: q for d, q in _year_2025().items() if d < day(6, 1)}
    new = {d: q if d >= day(6, 1) else Quantity(0.0) for d, q in _year_2025().items()}
    first, second = (day(1, 1), day(5, 31)), (day(6, 1), day(12, 31))
    check = check_bill(BILL, [(_gas_of(old), first, M3), (_gas_of(new), second, M3)])
    assert check.factor == pytest.approx(11.0)
    both = [(_gas_of(old), (day(1, 1), day(6, 10)), M3), (_gas_of(new), (day(5, 20), day(12, 31)), M3)]
    assert check_bill(BILL, both).missing == [day(6, 1) + timedelta(days=i) for i in range(10)]
    old |= {day(6, 1) + timedelta(days=i): Quantity(0.0) for i in range(10)}
    both[0] = (_gas_of(old), both[0][1], M3)
    assert check_bill(BILL, both).factor == pytest.approx(11.0)


def test_device_in_kwh_on_the_same_meter() -> None:
    """Its share of the bill is not known in m³, also if it was replaced by one in m³."""
    old = {d: q for d, q in _year_2025().items() if d < day(6, 1)}
    new = {d: q for d, q in _year_2025().items() if d >= day(6, 1)}
    check = check_bill(
        BILL, [(_gas_of(old), (day(1, 1), day(5, 31)), KWH), (_gas_of(new), (day(6, 1), day(12, 31)), M3)]
    )
    assert (check.mixed, check.missing, check.factor) == (True, [], None)
    # One that burned nothing does not matter.
    idle = {d: Quantity(0.0) for d in _year_2025()}
    assert check_bill(BILL, [(_gas_of(_year_2025()), ALWAYS, M3), (_gas_of(idle), None, KWH)]).factor


def test_circuit_without_a_single_day() -> None:
    """Hot water is reported, but only as a year value. The bill has its gas too, so every day is missing."""
    october = {day(10, d): Quantity(3.0) for d in range(1, 32)}
    bill = Bill(1240.0, day(10, 1), day(10, 31))
    check = check_bill(bill, [(_gas_of(october, strict=True), ALWAYS, M3)])
    assert (len(check.missing), check.factor) == (31, None)  # not 1240 / 93 = 13.3
    # A circuit the device does not have is missing nowhere.
    check = check_bill(bill, [(_gas_of(october, strict=True, entered_only={"dhw"}), ALWAYS, M3)])
    assert (check.missing, check.factor) == ([], pytest.approx(1240 / 93))
    # The costs stay as they were: nothing is marked because of it.
    costs = daily_costs(october, {}, None, M3, [A, B])
    assert not any(cost.incomplete for cost in costs.values())


def test_fuel_cell_needs_its_total() -> None:
    """Also in entered months: heating and hot water are not all the gas of the bill."""
    heating = {day(11, 1): Quantity(3.0), day(12, 1): Quantity(3.0, True)}
    assert [g.incomplete for g in daily_use(heating, {}, {}).values()] == [True, True]
    gas = daily_use(heating, {}, {day(11, 1): Quantity(5.0)})
    assert [(g.quantity, g.incomplete) for g in gas.values()] == [(5.0, False), (3.0, True)]


def test_tariff_with_a_bill() -> None:
    data = {"valid_from": "2025-01-01", "price": 0.1,
            "bill": {"kwh": 12155, "from": "2025-01-01", "to": "2025-11-15", "factor": 11.0}}
    tariff = read_tariff(data)
    assert (tariff.bill, tariff.factor) == (BILL, 11.0)
    assert read_tariff(TARIFF_A).bill is None


# ----------------------------------------------------- circuits and several devices


def test_total_is_the_sum_of_its_parts() -> None:
    heating = {day(11, 1): Quantity(3.0), day(11, 2): Quantity(4.0)}
    hot_water = {day(11, 1): Quantity(0.5)}
    costs = daily_costs(heating, hot_water, None, M3, [A])
    first, second = costs.values()
    assert first.energy == pytest.approx(first.heating + first.hot_water)
    assert first.total == pytest.approx(3.5 * 10.8 * 0.1 + 0.4)
    assert (first.incomplete, second.incomplete) == (False, True)  # no hot water on the 2nd
    periods = summarize(costs, TODAY)
    assert periods.day["2025-11-02"].missing_days == 1
    assert periods.month["2025-11"].missing_days == 29


def test_fuel_cell_burns_more_than_heating_and_hot_water() -> None:
    heating = {day(11, 1): Quantity(3.0), day(11, 2): Quantity(3.0)}
    costs = daily_costs(heating, {}, {day(11, 1): Quantity(10.0)}, M3, [A])
    first, second = costs.values()
    assert (first.quantity, first.incomplete) == (10.0, False)
    assert first.energy == pytest.approx(10 * 10.8 * 0.1)
    # Without a total the parts count, marked as incomplete.
    assert (second.quantity, second.incomplete) == (3.0, True)


def test_boiler_that_is_off_in_summer_is_not_gone() -> None:
    heating_only = {day(4, d): Quantity(3.0) for d in range(1, 11)}
    assert used_range([heating_only], day(8, 12)) == (day(4, 1), day(8, 12))
    # An older diary than its days
    assert used_range([heating_only], day(4, 5)) == (day(4, 1), day(4, 10))
    hot_water = {day(8, d): Quantity(0.0) for d in range(1, 13)}  # two weeks away
    costs = daily_costs({}, hot_water, None, M3, [A], [(day(4, 1), day(8, 12))])
    assert sum(c.standing for c in costs.values()) == 0


def test_standing_charge_only_for_a_single_gas_device() -> None:
    old = {day(11, d): Quantity(3.0) for d in range(1, 11)}
    new = {day(11, d): Quantity(0.0 if d < 10 else 4.0) for d in range(1, 21)}
    ranges = [used_range([old]), used_range([new])]
    assert ranges == [(day(11, 1), day(11, 10)), (day(11, 10), day(11, 20))]
    assert used_range([{day(11, 1): Quantity(0.0)}]) is None
    replaced = daily_costs(old, {}, None, M3, [A], [ranges[1]])
    current = daily_costs(new, {}, None, M3, [A], [ranges[0]])
    # A replaced boiler: one charge per day, none on the day both ran.
    assert [d.day for d, c in replaced.items() if c.standing] == list(range(1, 10))
    assert [d.day for d, c in current.items() if c.standing] == list(range(11, 21))
    assert all(c.energy == pytest.approx(3.0 * 10.8 * 0.1) for c in replaced.values())


# --------------------------------------------------------------------- closed years

LAST_YEAR = {"heating": {"2024": 900.0, "2025": 1200.0}, "dhw": {"2024": 100.0, "2025": 200.0}}


def _filled(tariffs, heating, years=LAST_YEAR, others=()):
    costs = daily_costs(heating, {}, None, M3, tariffs, others)
    periods = summarize(costs, TODAY)
    fill_years(periods, {"heating": heating}, years, M3, tariffs, TODAY, others)
    return periods.year


def test_year_without_days_comes_from_the_year_value() -> None:
    tariff = Tariff(day(1, 1, 2024), 0.1, 10.0, 366.0)
    years = _filled([tariff], {day(12, d): Quantity(5.0) for d in range(1, 32)})
    assert list(years) == ["2024", "2025"]
    assert years["2024"].cost == pytest.approx(1000 + 366)
    assert (years["2024"].estimated_days, years["2024"].missing_days) == (366, 0)
    assert years["2025"].cost == pytest.approx(1400 + 366)
    assert years["2025"].heating + years["2025"].hot_water == pytest.approx(years["2025"].energy)
    assert years["2025"].estimated_days == 365 - 31


def test_year_with_two_prices_is_not_filled() -> None:
    """The rest cannot be split, and a year the tariffs do not cover stays open."""
    quantities = {day(12, d): Quantity(5.0) for d in range(1, 32)}
    years = _filled([A, B], quantities)
    assert list(years) == ["2025"]
    assert (years["2025"].quantity, years["2025"].missing_days) == (155, 334)


def test_year_value_below_the_known_days_takes_nothing_away() -> None:
    tariff = Tariff(day(1, 1), 0.1, 10.0)
    quantities = {day(12, d): Quantity(50.0) for d in range(1, 32)}
    year = _filled([tariff], quantities)["2025"]
    # 1550 m³ of heating are known, Viessmann says 1200; hot water is 200.
    assert (year.heating, year.hot_water) == (1550, 200)
    # Gas, energy and cost speak of the same 1750 m³.
    assert (year.quantity, year.kwh, year.energy) == (1750, 17500, 1750)


def test_year_of_a_fuel_cell() -> None:
    """All gas counts, not only heating and hot water; and never less than these two."""
    tariff = Tariff(day(1, 1), 0.1, 10.0)
    quantities = {day(12, 1): Quantity(5.0)}
    year = _filled([tariff], quantities, {"total": {"2025": 3000.0}, **LAST_YEAR})["2025"]
    assert (year.quantity, year.energy, year.heating, year.hot_water) == (3000, 3000, 1200, 200)
    year = _filled([tariff], quantities, {"total": {"2025": 1000.0}, **LAST_YEAR})["2025"]
    assert (year.quantity, year.energy) == (1400, 1400)


def test_year_needs_every_circuit_and_a_factor() -> None:
    tariff = Tariff(day(1, 1), 0.1, 10.0)
    quantities = {day(12, 1): Quantity(5.0)}
    only_heating = {"heating": {"2025": 1200.0}, "dhw": {}}
    assert _filled([tariff], quantities, only_heating)["2025"].quantity == 5
    assert _filled([Tariff(day(1, 1), 0.1, None)], quantities) == {}


def test_complete_year_stays_as_it_is() -> None:
    tariff = Tariff(day(1, 1), 0.1, 10.0)
    year = _filled([tariff], _year_2025(), {"heating": {"2025": 1500.0}})["2025"]
    assert round(year.quantity, 6) == 1400


def test_day_that_just_began_is_not_missing() -> None:
    quantities = {day(1, d, 2026): Quantity(5.0) for d in range(1, 10)}
    tariff = Tariff(day(1, 1), 0.1, 10.0)
    periods = summarize(daily_costs(quantities, {}, None, M3, [tariff]), TODAY)
    assert periods.month["2026-01"].missing_days == 0
    assert periods.year["2026"].missing_days == 0
