"""The price of electricity from a sensor: the price at a time and the average of a day. Invented numbers."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from custom_components.vicare_extras.costs import (
    KWH,
    Period,
    Periods,
    Quantity,
    Tariff,
    daily_costs,
    fill_years,
    read_tariff,
    summarize,
)
from custom_components.vicare_extras.prices import DayPrice, PriceLine, PricePoint, Restart, unit_factor

SENSOR = "sensor.test_price"
DAY = datetime(2027, 1, 10, tzinfo=timezone.utc)
NEXT = DAY + timedelta(days=1)


def at(hour: float) -> datetime:
    return DAY + timedelta(hours=hour)


@pytest.mark.parametrize(
    ("unit", "currency", "factor"),
    [
        ("CHF/kWh", "CHF", 1.0),
        ("EUR/MWh", "EUR", 0.001),
        ("€/kWh", "EUR", 1.0),
        ("Fr./kWh", "CHF", 1.0),
        (" eur / kWh ", "EUR", 1.0),
        ("EUR/Wh", "EUR", 1000.0),
        ("EUR/kWh", "CHF", None),
        ("ct/kWh", "EUR", 0.01),
        ("Cent/kWh", "CHF", 0.01),
        ("Rp./kWh", "CHF", 0.01),
        ("Rp/kWh", "EUR", None),
        ("p/kWh", "GBP", 0.01),
        ("p/kWh", "EUR", None),
        ("øre/kWh", "NOK", 0.01),
        ("öre/kWh", "SEK", 0.01),
        ("¢/kWh", "USD", 0.01),
        ("ct/MWh", "EUR", 0.00001),
        ("ct/m³", "EUR", None),
        ("EUR/m³", "EUR", None),
        ("kWh", "EUR", None),
        (None, "EUR", None),
    ],
)
def test_unit_of_a_price(unit, currency: str, factor: float | None) -> None:
    assert unit_factor(unit, currency) == (pytest.approx(factor) if factor else None)


def test_price_at_a_time() -> None:
    line = PriceLine([PricePoint(at(0), 0.2), PricePoint(at(0.25), 0.3), PricePoint(at(6), 0.1)])
    assert line.at(at(-1)) is None
    assert [line.at(at(hour)) for hour in (0, 0.2, 0.25, 5.99, 6, 30)] == [0.2, 0.2, 0.3, 0.3, 0.1, 0.1]
    assert PriceLine([]).at(at(1)) is None


def test_points_in_any_order() -> None:
    line = PriceLine([PricePoint(at(6), 0.1), PricePoint(at(0), 0.2)])
    assert (line.at(at(1)), line.at(at(7))) == (0.2, 0.1)


def test_last_price_goes_on_for_two_hours() -> None:
    """Unavailable from 10:00: 0.2 until 12:00, then nothing until it is back at 15:00."""
    line = PriceLine(
        [PricePoint(at(0), 0.2), PricePoint(at(10), None), PricePoint(at(11), None), PricePoint(at(15), 0.4)]
    )
    assert [line.at(at(hour)) for hour in (9, 10, 11.9, 12, 14.9, 15)] == [0.2, 0.2, 0.2, None, None, 0.4]
    day = line.mean(DAY, NEXT)
    assert day == DayPrice(pytest.approx((12 * 0.2 + 9 * 0.4) / 21), pytest.approx(21 / 24))
    # The replacement price counts for the three hours without any.
    assert day.with_replacement(0.5) == pytest.approx((12 * 0.2 + 9 * 0.4 + 3 * 0.5) / 24)


def test_back_within_two_hours() -> None:
    line = PriceLine([PricePoint(at(0), 0.2), PricePoint(at(10), None), PricePoint(at(11), 0.4)])
    assert [line.at(at(hour)) for hour in (10.5, 11, 13)] == [0.2, 0.4, 0.4]
    assert line.mean(DAY, NEXT) == DayPrice(pytest.approx((11 * 0.2 + 13 * 0.4) / 24), 1.0)


def test_no_value_at_first() -> None:
    line = PriceLine([PricePoint(at(-5), None), PricePoint(at(18), 0.3)])
    assert line.at(at(1)) is None
    assert line.mean(DAY, NEXT) == DayPrice(pytest.approx(0.3), pytest.approx(0.25))


def test_average_weighted_by_time() -> None:
    """A quarter of an hour at 0.9 counts a 96th of the day."""
    line = PriceLine([PricePoint(at(-3), 0.1), PricePoint(at(12), 0.9), PricePoint(at(12.25), 0.1)])
    assert line.mean(DAY, NEXT) == DayPrice(pytest.approx(0.1 + 0.8 / 96), 1.0)
    # The day so far, and a day of 23 hours
    assert line.mean(DAY, at(12)) == DayPrice(pytest.approx(0.1), 1.0)
    assert line.mean(DAY, at(23)).mean == pytest.approx(0.1 + 0.8 * 0.25 / 23)


def test_a_day_without_any_price() -> None:
    assert PriceLine([]).mean(DAY, NEXT) is None
    assert PriceLine([PricePoint(at(30), 0.2)]).mean(DAY, NEXT) is None
    assert PriceLine([PricePoint(at(1), 0.2)]).mean(DAY, DAY) is None


# ------------------------------------------------------------------ costs


def _tariffs() -> list[Tariff]:
    return [
        read_tariff({"valid_from": "2026-01-01", "price": 0.3}),
        read_tariff({"valid_from": "2027-01-01", "price": 0.25, "price_entity": SENSOR}),
    ]


def test_tariff_with_a_sensor() -> None:
    fixed, dynamic = _tariffs()
    assert (fixed.price_entity, dynamic.price_entity, dynamic.price) == (None, SENSOR, 0.25)
    assert read_tariff({"valid_from": "2027-01-01", "price": 0.25, "price_entity": ""}).price_entity is None


def test_cost_of_a_day_at_its_average_price() -> None:
    days = [date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 2), date(2027, 1, 3)]
    heating = {day: Quantity(10.0) for day in days}
    hot_water = {day: Quantity(2.0) for day in days}
    prices = {
        SENSOR: {days[0]: DayPrice(9.0, 1.0), days[1]: DayPrice(0.4, 1.0), days[2]: DayPrice(0.1, 0.5)},
        "sensor.other": {days[3]: DayPrice(9.0, 1.0)},
    }
    costs = daily_costs(heating, hot_water, None, KWH, _tariffs(), prices=prices)
    # The fixed tariff knows nothing of the sensor.
    assert (costs[days[0]].energy, costs[days[0]].estimated, costs[days[0]].sensor_price) == (pytest.approx(3.6), False, False)
    assert (costs[days[1]].heating, costs[days[1]].hot_water) == (pytest.approx(4.0), pytest.approx(0.8))
    assert (costs[days[1]].estimated, costs[days[1]].sensor_price) == (True, True)
    # Half the day at 0.1, the other half at the replacement price.
    assert costs[days[2]].energy == pytest.approx(12 * (0.05 + 0.125))
    # No price of this sensor: the replacement price, still an estimate.
    assert (costs[days[3]].energy, costs[days[3]].estimated, costs[days[3]].sensor_price) == (pytest.approx(3.0), True, False)
    assert daily_costs(heating, hot_water, None, KWH, _tariffs())[days[1]].energy == pytest.approx(3.0)

    periods = summarize(costs, date(2027, 1, 4))
    january = periods.month["2027-01"]
    assert (january.days, january.estimated_days, january.sensor_price_days) == (3, 3, 2)
    assert periods.month["2026-12"].sensor_price_days == 0


def test_a_closed_year_with_a_sensor_is_not_completed() -> None:
    """Viessmann's year value has no days, so no price."""
    tariffs = [read_tariff({"valid_from": "2025-01-01", "price": 0.25, "price_entity": SENSOR})]
    periods = Periods()
    fill_years(periods, {"heating": {}}, {"heating": {"2026": 3000.0}}, KWH, tariffs, date(2027, 1, 4))
    assert periods.year == {}
    fixed = [read_tariff({"valid_from": "2025-01-01", "price": 0.25})]
    fill_years(periods, {"heating": {}}, {"heating": {"2026": 3000.0}}, KWH, fixed, date(2027, 1, 4))
    assert periods.year["2026"].energy == pytest.approx(750.0)
    assert Period().sensor_price_days == 0


def test_home_assistant_was_off() -> None:
    """Off from 6 to 16: the price of before goes on for two hours, then nobody knows until the sensor is back."""
    points = [PricePoint(at(0), 0.2), PricePoint(at(5), 0.3), PricePoint(at(16.5), 0.5)]
    line = PriceLine(points, [Restart(at(16), at(6))])
    assert [line.at(at(hour)) for hour in (5.5, 7.9, 8.1, 16.2, 16.5)] == [0.3, 0.3, None, None, 0.5]
    assert line.mean(at(0), at(24)) == DayPrice(pytest.approx((5 * 0.2 + 3 * 0.3 + 7.5 * 0.5) / 15.5), pytest.approx(15.5 / 24))
    # Without the restart the 0.30 would count for all of it.
    assert PriceLine(points).at(at(12)) == 0.3


def test_short_restart_changes_nothing() -> None:
    """Back within two hours with the same price: no gap, also for a sensor that seldom changes."""
    points = [PricePoint(at(0), 0.2), PricePoint(at(10, ), 0.2)]
    line = PriceLine(points, [Restart(at(10) - timedelta(seconds=1), at(9.9))])
    assert line.mean(at(0), at(24)) == DayPrice(pytest.approx(0.2), 1.0)


def test_crash_counts_from_the_last_change() -> None:
    """Nobody wrote down when it went off."""
    points = [PricePoint(at(0), 0.2), PricePoint(at(5), 0.3), PricePoint(at(16.5), 0.5)]
    line = PriceLine(points, [Restart(at(16))])
    assert [line.at(at(hour)) for hour in (6.9, 7.1, 16.6)] == [0.3, None, 0.5]
    # A restart before the first price of the sensor says nothing.
    assert PriceLine(points, [Restart(at(-1))]).at(at(1)) == 0.2
    # A stop after the restart cannot be.
    assert PriceLine(points, [Restart(at(6), at(7))]).at(at(12)) == 0.3
