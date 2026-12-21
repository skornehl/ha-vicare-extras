"""What a meter counted, per five minutes and per day (pure, invented numbers)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.vicare_extras.meter import (
    BACKWARDS,
    GAP,
    NO_STATE,
    WINDOW,
    ChargingLog,
    MeterDay,
    Part,
    Row,
    energy_windows,
    expected_windows,
    meter_days,
    power_windows,
    read_meter,
)

START = datetime(2027, 1, 12, 8, 0, tzinfo=UTC)


def at(minutes: float) -> datetime:
    return START + timedelta(minutes=minutes)


def test_energy_from_the_running_sum() -> None:
    rows = [Row(at(-5), 100.0), Row(at(0), 100.5), Row(at(5), 100.7)]
    windows, reasons = energy_windows(rows, at(0))
    assert windows == {at(0): pytest.approx(0.5), at(5): pytest.approx(0.2)}
    assert reasons == {}


def test_first_row_is_only_a_start() -> None:
    windows, reasons = energy_windows([Row(at(0), 7.0), Row(at(5), 7.3)], at(0))
    assert windows == {at(5): pytest.approx(0.3)}
    assert energy_windows([], at(0)) == ({}, {})


def test_gap_is_spread_evenly() -> None:
    """Home Assistant was off for 15 minutes: the meter counted on."""
    rows = [Row(at(0), 10.0), Row(at(20), 11.2), Row(at(25), 11.3)]
    windows, reasons = energy_windows(rows, at(0))
    assert [windows[at(m)] for m in (5, 10, 15, 20)] == [pytest.approx(0.3)] * 4
    assert windows[at(25)] == pytest.approx(0.1)
    assert reasons == {at(m): GAP for m in (5, 10, 15, 20)}


def test_gap_that_begins_before_the_first_day() -> None:
    rows = [Row(at(-10), 10.0), Row(at(5), 10.9)]
    windows, reasons = energy_windows(rows, at(0))
    # Three windows share it, the one before `first` is not counted.
    assert windows == {at(0): pytest.approx(0.3), at(5): pytest.approx(0.3)}
    assert set(reasons.values()) == {GAP}


def test_meter_that_went_backwards() -> None:
    rows = [Row(at(0), 10.0), Row(at(5), 3.0), Row(at(10), 3.4), Row(at(15), None)]
    windows, reasons = energy_windows(rows, at(0))
    assert windows == {at(5): 0.0, at(10): pytest.approx(0.4)}
    assert reasons == {at(5): BACKWARDS}


def test_power_sensor() -> None:
    rows = [Row(at(-5), mean=9.0), Row(at(0), mean=1.2), Row(at(10), mean=0.6), Row(at(15), mean=-0.1), Row(at(20))]
    windows, reasons = power_windows(rows, at(0))
    # Nothing for the window without a row.
    assert windows == {at(0): pytest.approx(0.1), at(10): pytest.approx(0.05), at(15): 0.0}
    assert reasons == {}


def test_log_of_hot_water() -> None:
    log = ChargingLog()
    assert log.note(at(0), False)
    assert not log.note(at(5), False)
    assert log.note(at(10), True, at(7))
    assert log.note(at(15), False)
    assert log.entries == [(at(0), False), (at(7), True), (at(15), False)]
    assert log.shares(at(0), at(5)) == (0.0, 1.0, 0.0)
    assert log.shares(at(5), at(10)) == pytest.approx((0.6, 0.4, 0.0))
    assert log.shares(at(10), at(15)) == (1.0, 0.0, 0.0)
    # Before the first look nothing is known, and not long after the last one.
    assert log.shares(at(-5), at(0)) == (0.0, 0.0, 1.0)
    assert log.shares(at(20), at(25)) == (0.0, 1.0, 0.0)
    assert log.shares(at(25), at(30)) == (0.0, 0.0, 1.0)
    assert ChargingLog().shares(at(0), at(5)) == (0.0, 0.0, 1.0)


def test_log_with_a_time_that_cannot_be() -> None:
    """A fetch time of before the last entry, or in the future, is not believed."""
    log = ChargingLog([(at(0), False)], at(0))
    log.note(at(5), True, at(-3))
    log.note(at(6), False, at(9))
    log.note(at(6), True)
    assert log.entries == [(at(0), False), (at(5), True), (at(6), False), (at(6) + timedelta(microseconds=1), True)]


def test_log_nobody_wrote_for_a_while() -> None:
    log = ChargingLog()
    log.note(at(0), True)
    log.note(at(60), True)
    assert log.entries == [(at(0), True), (at(0), None), (at(60), True)]
    assert log.shares(at(30), at(35)) == (0.0, 0.0, 1.0)
    log.note(at(65), None)
    assert log.shares(at(65), at(70)) == (0.0, 0.0, 1.0)
    # Nothing known before and after: no entry for the time in between.
    log.note(at(200), None)
    assert log.entries[-1] == (at(65), None)


def test_log_forgets_what_is_old() -> None:
    log = ChargingLog()
    for day in range(40):
        log.note(START + timedelta(days=day), day % 2 == 0)
        log.note(START + timedelta(days=day, minutes=5), day % 2 == 0)
    # The last entry before the limit stays: it says what was going on at the limit.
    # As long as the recorder may keep the days that are priced again.
    assert log.entries[0][0] <= START + timedelta(days=39, minutes=5) - timedelta(days=32) < log.entries[1][0]
    assert log.shares(START + timedelta(days=10), START + timedelta(days=10, minutes=5)) == (1.0, 0.0, 0.0)


def test_days_of_a_meter() -> None:
    zone = ZoneInfo("Europe/Zurich")
    log = ChargingLog()
    midnight = datetime(2027, 1, 13, tzinfo=zone)
    log.note(midnight - timedelta(minutes=30), False)
    for step in range(1, 13):
        when = midnight - timedelta(minutes=30) + step * WINDOW
        log.note(when, step in (5, 6, 7))
    windows = {midnight + (step - 6) * WINDOW: 0.1 for step in range(12)}
    days = meter_days(
        windows, {midnight: GAP}, log, lambda start: start.astimezone(zone).date(), lambda when: 0.2 if when < midnight else 0.4
    )
    before, after = days[date(2027, 1, 12)], days[date(2027, 1, 13)]
    # Hot water in the last five minutes of the day and the first ten of the next.
    assert (before.heating.kwh, before.hot_water.kwh, before.windows) == (pytest.approx(0.5), pytest.approx(0.1), 6)
    assert (after.heating.kwh, after.hot_water.kwh) == (pytest.approx(0.4), pytest.approx(0.2))
    assert before.heating.cost == pytest.approx(0.5 * 0.2) and after.hot_water.cost == pytest.approx(0.2 * 0.4)
    assert (before.reasons, after.reasons) == (set(), {GAP})
    assert after.kwh == pytest.approx(0.6)

    without = meter_days(windows, {}, ChargingLog(), lambda start: start.astimezone(zone).date())
    day = without[date(2027, 1, 13)]
    assert (day.unknown.kwh, day.unknown.cost, day.reasons) == (pytest.approx(0.6), None, {NO_STATE})
    assert day.split(None) == (pytest.approx(0.6), 0.0)
    assert day.split(0.75) == (pytest.approx(0.45), pytest.approx(0.15))


def test_window_without_a_price_has_no_cost() -> None:
    part = Part()
    part.add(0.0, None)
    assert part.cost == 0.0
    part.add(1.0, 0.3)
    part.add(1.0, None)
    part.add(1.0, 0.3)
    assert (part.kwh, part.cost) == (3.0, None)


def test_stored_day() -> None:
    day = MeterDay(Part(1.23456, 0.3), Part(0.5, None), Part(0.0, 0.0), 288, {GAP, NO_STATE})
    stored = day.dump()
    assert stored == {
        "heating": [1.2346, 0.3], "dhw": [0.5, None], "unknown": [0.0, 0.0], "windows": 288, "estimated": ["gap", "no_state"],
    }
    assert MeterDay.load(stored) == MeterDay(Part(1.2346, 0.3), Part(0.5, None), Part(0.0, 0.0), 288, {GAP, NO_STATE})


def test_days_when_the_clocks_change() -> None:
    zone = ZoneInfo("Europe/Zurich")
    def midnight(day: date) -> datetime:
        return datetime(day.year, day.month, day.day, tzinfo=zone)

    assert expected_windows(midnight(date(2027, 3, 28)), midnight(date(2027, 3, 29))) == 276
    assert expected_windows(midnight(date(2027, 10, 31)), midnight(date(2027, 11, 1))) == 300
    assert expected_windows(midnight(date(2027, 1, 12)), midnight(date(2027, 1, 13))) == 288


def test_meter_as_entered() -> None:
    meter = read_meter({"device": "a_device", "meter": "sensor.test_meter", "since": "2027-01-13"})
    assert (meter.since, meter.rod_meter, meter.rod_in_meter, meter.with_rod) == (date(2027, 1, 13), None, False, False)
    assert read_meter({"device": "a", "meter": "sensor.m", "since": "2027-01-13", "rod_in_meter": True}).with_rod
    assert read_meter({"device": "a", "meter": "sensor.m", "since": "2027-01-13", "rod_meter": "sensor.rod"}).with_rod
