"""Daily electricity statistics: pure logic (issue #28)."""

from __future__ import annotations

from datetime import date

from custom_components.vicare_extras.statistics_import import closed_days, new_rows, statistic_id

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


def test_new_rows_continue_the_sum_and_skip_known_days() -> None:
    days = closed_days(_power())
    first = new_rows(days, None, 0.0)
    assert len(first) == 7
    assert first[-1] == (date(2026, 12, 3), 8.4, round(sum(DAYS[1:]), 3))
    # next day: the array moved on by one; only 04.12 is new
    later = closed_days(_power([2.0, 9.9, *DAYS[:6]], ts="2026-12-05T10:00:00Z"))
    rows = new_rows(later, first[-1][0], first[-1][2])
    assert rows == [(date(2026, 12, 4), 9.9, round(first[-1][2] + 9.9, 3))]
    # same data again: nothing
    assert new_rows(later, rows[-1][0], rows[-1][2]) == []


def test_gap_after_downtime_is_filled() -> None:
    days = closed_days(_power())
    rows = new_rows(days, date(2026, 11, 29), 100.0)
    assert [r[0] for r in rows] == [date(2026, 11, d) for d in (30,)] + [date(2026, 12, d) for d in (1, 2, 3)]
    assert rows[-1][2] == round(100 + 10.5 + 13.8 + 10.5 + 8.4, 3)
