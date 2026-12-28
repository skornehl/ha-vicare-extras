"""What a meter counted, per five minutes and per day (pure, invented numbers)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.vicare_extras.meter import (
    BACKWARDS,
    BRIDGED_GAP,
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


@pytest.mark.parametrize(("state", "shares"), [(False, (0.0, 1.0, 0.0)), (True, (1.0, 0.0, 0.0))])
def test_short_gap_between_equal_states(state: bool, shares: tuple[float, float, float]) -> None:
    """A fetch failed: what was going on before and after it was going on in between."""
    log = ChargingLog()
    log.note(at(0), state)
    log.note(at(6), None, at(5))
    # Not known as long as the gap is open.
    assert log.shares(at(5), at(10)) == (0.0, 0.0, 1.0)
    log.note(at(7), state)
    # The log keeps the gap, it is bridged when it is read.
    assert log.entries == [(at(0), state), (at(5), None), (at(7), state)]
    assert log.shares(at(5), at(10)) == shares
    assert log.shares(at(5.5), at(6.5)) == shares


@pytest.mark.parametrize("before", [False, True])
def test_short_gap_between_different_states(before: bool) -> None:
    """Nobody knows when it changed: no guess."""
    log = ChargingLog()
    log.note(at(0), before)
    log.note(at(5), None)
    log.note(at(7), not before)
    assert log.shares(at(5), at(7)) == (0.0, 0.0, 1.0)
    assert log.shares(at(5), at(10))[2] == pytest.approx(0.4)


def test_how_long_a_bridged_gap_may_be() -> None:
    assert BRIDGED_GAP == timedelta(minutes=10)  # as docs/electricity-costs.md says
    for length, unknown in ((BRIDGED_GAP, 0.0), (BRIDGED_GAP + timedelta(seconds=1), 1.0)):
        log = ChargingLog([(at(0), False), (at(5), None), (at(5) + length, False)], at(20))
        assert log.shares(at(5), at(10)) == (0.0, 1.0 - unknown, unknown)


def test_each_gap_on_its_own() -> None:
    log = ChargingLog(
        [
            (at(0), False), (at(5), None), (at(6), False),  # bridged
            (at(10), None), (at(11), True),  # it changed
            (at(15), None), (at(16), True),  # bridged
            (at(20), None), (at(40), True),  # too long
        ],
        at(45),
    )
    assert log.shares(at(5), at(10)) == (0.0, 1.0, 0.0)
    assert log.shares(at(10), at(15)) == pytest.approx((0.8, 0.0, 0.2))
    assert log.shares(at(15), at(20)) == (1.0, 0.0, 0.0)
    assert log.shares(at(20), at(40)) == (0.0, 0.0, 1.0)
    assert log.shares(at(0), at(40)) == pytest.approx((9 / 40, 10 / 40, 21 / 40))


def test_gap_at_an_end_of_the_log() -> None:
    """Without a state on both sides there is nothing to compare."""
    log = ChargingLog([(at(0), None), (at(2), False), (at(10), None)], at(11))
    assert log.shares(at(0), at(5)) == pytest.approx((0.0, 0.6, 0.4))
    assert log.shares(at(10), at(15)) == (0.0, 0.0, 1.0)
    # The last entry is not what was going on before the first one.
    log = ChargingLog([(at(0), None), (at(2), False)], at(5))
    assert log.shares(at(0), at(5)) == pytest.approx((0.0, 0.6, 0.4))


def test_restart_in_a_gap() -> None:
    """The log is stored with the gap still open; what comes after the restart decides."""
    for back, shares in ((8, (0.0, 1.0, 0.0)), (30, (0.0, 0.0, 1.0))):
        before = ChargingLog()
        before.note(at(0), False)
        before.note(at(5), None)
        log = ChargingLog(before.entries, before.seen)
        log.note(at(back), False)
        assert log.shares(at(5), at(back)) == shares


def test_day_with_many_short_gaps() -> None:
    """A look every minute, many of them without data, also around midnight: no estimate, at the same cost."""
    log = ChargingLog()
    for minute in range(991):
        # Midnight is 960 minutes after START.
        log.note(at(minute), None if minute % 48 == 20 or minute in (959, 960) else False)
    assert sum(state is None for _, state in log.entries) == 22
    windows = {at(minutes): 0.1 for minutes in range(0, 990, 5)}

    def price(when: datetime) -> float:
        return 0.2 if when < at(300) else 0.4

    def days(log: ChargingLog) -> dict[date, MeterDay]:
        return meter_days(windows, {}, log, lambda start: start.date(), price)

    bridged, unknown = days(log), days(ChargingLog())
    assert [day.reasons for day in bridged.values()] == [set(), set()]
    assert [day.reasons for day in unknown.values()] == [{NO_STATE}, {NO_STATE}]
    for day, counted in bridged.items():
        assert (counted.unknown.kwh, counted.hot_water.kwh) == (0.0, 0.0)
        # With and without Viessmann's values to split the unknown part by.
        for share in (None, 0.75):
            assert sum(counted.split(share)) == pytest.approx(sum(unknown[day].split(share)))
            costs, before = counted.split_cost(share), unknown[day].split_cost(share)
            assert costs is not None and before is not None and sum(costs) == pytest.approx(sum(before))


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
