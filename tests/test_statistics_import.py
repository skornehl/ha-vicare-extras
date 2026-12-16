"""Daily electricity statistics: pure logic (issue #28)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timezone, timedelta
import zoneinfo

from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.power_check import GAS
from custom_components.vicare_extras.statistics_import import (
    base_sum,
    closed_days,
    cumulative,
    fill_gaps,
    fetch_date,
    hour_start,
    row_day,
    statistic_id,
)

from .common import feature

DAYS = [0.4, 8.4, 10.5, 13.8, 10.5, 13.2, 18.6, 18.6]


def _power(values=DAYS, ts: str | None = "2026-12-04T11:10:21.327Z") -> dict:
    extra = {"timestamp": ts} if ts else {}
    return feature(
        "heating.power.consumption.heating",
        {"day": {"type": "array", "value": values, "unit": "kilowattHour"}},
        **extra,
    )


def test_statistic_id_is_valid() -> None:
    assert statistic_id("7633-Gw_0.Dev 1", "dhw") == "vicare_extras:7633_gw_0_dev_1_electricity_dhw"
    assert statistic_id("7633-Gw_0.Dev 1", "dhw", GAS) == "vicare_extras:7633_gw_0_dev_1_gas_dhw"


def test_closed_days_leave_out_the_running_day() -> None:
    days = closed_days(_power())
    assert days[0] == (date(2026, 11, 27), 18.6)
    assert days[-1] == (date(2026, 12, 3), 8.4)
    assert len(days) == 7
    assert date(2026, 12, 4) not in dict(days)


def test_closed_days_skip_bad_values() -> None:
    days = dict(closed_days(_power([1, None, -2, True, "x", 3.5])))
    assert days == {date(2026, 11, 29): 3.5}


def test_closed_days_need_timestamp_and_array() -> None:
    assert closed_days(_power(ts=None)) == []
    assert closed_days(feature("heating.power.consumption.heating", {}, timestamp="2026-12-04T11:00:00Z")) == []


def test_cumulative_from_base() -> None:
    days = closed_days(_power())
    rows = cumulative(days, 100.0)
    assert rows[0] == (date(2026, 11, 27), 18.6, 118.6)
    assert rows[-1] == (date(2026, 12, 3), 8.4, round(100 + sum(DAYS[1:]), 3))
    assert cumulative([(date(2026, 12, 1), 117.30000000000001)], 0)[0][1] == 117.3


def test_base_sum_uses_the_day_before_the_window() -> None:
    oldest = date(2026, 11, 27)
    stored = [
        (date(2026, 11, 25), 5.0, 50.0),
        (date(2026, 11, 26), 6.0, 56.0),
        (date(2026, 11, 27), 18.0, 74.0),  # will be rewritten
    ]
    assert base_sum(stored, oldest) == 56.0
    # only days inside the window stored: earliest sum minus its value
    assert base_sum(stored[2:], oldest) == 56.0
    assert base_sum([], oldest) == 0.0


def test_rewriting_the_window_keeps_sums_consistent() -> None:
    """A corrected day and the next day: the old rows are overwritten, not added."""
    first = cumulative(closed_days(_power()), 0.0)
    stored = [(d, v, s) for d, v, s in first]
    # next day: 03.12. corrected from 8.4 to 9.0, 04.12. closed with 9.9
    later = closed_days(_power([2.0, 9.9, 9.0, *DAYS[2:7]], ts="2026-12-05T10:00:00Z"))
    rows = cumulative(later, base_sum(stored[-8:], later[0][0]))
    by_day = {d: (v, s) for d, v, s in rows}
    assert by_day[date(2026, 12, 3)][0] == 9.0
    assert by_day[date(2026, 12, 4)][1] == round(sum(DAYS[1:]) - 8.4 + 9.0 + 9.9, 3)
    # 27.11. left the window; its stored sum is the base of 28.11.
    assert by_day[date(2026, 11, 28)][1] == round(first[0][2] + 18.6, 3)


def test_hour_start_and_row_day_round_trip() -> None:
    old = dt_util.get_default_time_zone()
    try:
        for tz in ("Europe/Berlin", "Asia/Kolkata", "America/St_Johns", "UTC"):
            dt_util.set_default_time_zone(zoneinfo.ZoneInfo(tz))
            for day in (date(2026, 3, 29), date(2026, 10, 25), date(2026, 12, 4)):
                start = hour_start(day)
                assert start.tzinfo is not None and start.minute == 0
                assert row_day(start) == day, (tz, day)
                # the daily view groups by the local date of the start
                assert dt_util.as_local(start).date() == day, (tz, day)
    finally:
        dt_util.set_default_time_zone(old)


def test_fetch_date_handles_naive_and_aware() -> None:
    assert fetch_date(None) is None
    aware = datetime(2026, 12, 4, 11, 0, tzinfo=UTC)
    assert fetch_date(aware) == dt_util.as_local(aware).date()
    naive = datetime(2026, 12, 4, 12, 0)
    assert fetch_date(naive) == dt_util.as_local(naive.astimezone()).date()
    assert fetch_date(datetime(2026, 12, 4, 12, 0, tzinfo=timezone(timedelta(hours=1)))) is not None


def test_fill_gaps_keeps_stored_values_of_missing_days() -> None:
    days = [(date(2026, 11, 27), 10.0), (date(2026, 11, 29), 10.0), (date(2026, 11, 30), 10.0)]
    stored = [
        (date(2026, 11, 26), 9.0, 9.0),
        (date(2026, 11, 27), 10.0, 19.0),
        (date(2026, 11, 28), 10.0, 29.0),
        (date(2026, 11, 29), 10.0, 39.0),
    ]
    filled = fill_gaps(days, stored)
    assert filled == [
        (date(2026, 11, 27), 10.0),
        (date(2026, 11, 28), 10.0),
        (date(2026, 11, 29), 10.0),
        (date(2026, 11, 30), 10.0),
    ]
    rows = cumulative(filled, base_sum(stored, filled[0][0]))
    assert [r[2] for r in rows] == [19.0, 29.0, 39.0, 49.0]
    # days outside the window and an empty window stay untouched
    assert fill_gaps([], stored) == []
    assert date(2026, 11, 26) not in dict(filled)


def test_closed_days_with_a_none_leave_a_gap_that_is_filled() -> None:
    days = closed_days(_power([0.4, 8.4, None, 13.8, 10.5, 13.2, 18.6, 18.6]))
    assert date(2026, 12, 2) not in dict(days)
    stored = [(date(2026, 12, 2), 10.5, 99.0)]
    assert dict(fill_gaps(days, stored))[date(2026, 12, 2)] == 10.5


def test_fill_gaps_keeps_a_missing_newest_day() -> None:
    """03.12. is None in this fetch while 01.12. was corrected."""
    days = [(date(2026, 12, 1), 12.0), (date(2026, 12, 2), 10.0)]
    stored = [
        (date(2026, 11, 30), 10.0, 100.0),
        (date(2026, 12, 1), 10.0, 110.0),
        (date(2026, 12, 2), 10.0, 120.0),
        (date(2026, 12, 3), 10.0, 130.0),
    ]
    filled = fill_gaps(days, stored, date(2026, 12, 3))
    assert filled[-1] == (date(2026, 12, 3), 10.0)
    rows = cumulative(filled, base_sum(stored, filled[0][0]))
    assert [r[2] for r in rows] == [112.0, 122.0, 132.0]
    # without the window end, only gaps between fetched days are filled
    assert date(2026, 12, 3) not in dict(fill_gaps(days, stored))
    # nothing after the window end
    assert dict(fill_gaps(days, stored, date(2026, 12, 2))).keys() == {date(2026, 12, 1), date(2026, 12, 2)}
