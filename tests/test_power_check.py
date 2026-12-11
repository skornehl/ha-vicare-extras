"""Frozen and inconsistent electricity arrays (issue #28).

The arrays are Dirk's Vitocal 250-A data: the two diagnostics he attached
(fetched 2026-12-03 13:49Z and 2026-12-04 11:10Z, both still current) and
the day arrays from his comment of 2026-12-08, where heating and total were
still the ones of 4 Dec while hot water had moved on. The ViCare app had
1 Dec 17.2, 2 Dec 15.2, 3 Dec 11.1, ... 7 Dec 17.2 kWh in total.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from custom_components.vicare_extras.power_check import (
    FROZEN,
    IMPLAUSIBLE,
    INCONSISTENT,
    OK,
    UNVERIFIED,
    ArrayCheck,
    adds_up,
    rolls_up,
)

from .common import feature, num

ZEROS = [0] * 11
DEC_3 = {
    "heating": (
        "2026-12-03T13:49:19.702Z",
        {
            "day": [5.3, 10.5, 13.8, 10.5, 13.2, 18.6, 18.6, 17.1],
            "week": [40.1, 117.3, 67.3, 80.5, 56.7],
            "month": [29.6, 332.3, *ZEROS],
            "year": [361.9, 0],
        },
    ),
    "dhw": (
        "2026-12-03T11:54:33.781Z",
        {
            "day": [1.3, 4.7, 3.4, 5.5, 2.9, 4.4, 7.4, 3.2],
            "week": [14.9, 33.3, 22.8, 27.7, 19.4],
            "month": [9.4, 108.7, *ZEROS],
            "year": [118.1, 0],
        },
    ),
    "total": (
        "2026-12-03T13:49:19.702Z",
        {
            "day": [6.6, 15.2, 17.2, 16, 16.1, 23, 26, 20.3],
            "week": [55, 150.6, 90.1, 108.2, 76.1],
            "month": [39, 441, *ZEROS],
            "year": [480.0, 0],
        },
    ),
}
DEC_4 = {
    "heating": (
        "2026-12-04T11:10:21.327Z",
        {
            "day": [0.4, 8.4, 10.5, 13.8, 10.5, 13.2, 18.6, 18.6],
            "week": [43.6, 117.3, 67.3, 80.5, 56.7],
            "month": [33.1, 332.3, *ZEROS],
            "year": [369.1, 0],
        },
    ),
    "dhw": (
        "2026-12-04T06:39:16.090Z",
        {
            "day": [1.8, 2.7, 4.7, 3.4, 5.5, 2.9, 4.4, 7.4],
            "week": [18.1, 33.3, 22.8, 27.7, 19.4],
            "month": [12.6, 108.7, *ZEROS],
            "year": [121.3, 0],
        },
    ),
    "total": (
        "2026-12-04T11:10:21.327Z",
        {
            "day": [0.4, 11.1, 15.2, 17.2, 16, 16.1, 23, 26],
            "week": [59.9, 150.6, 90.1, 108.2, 76.1],
            "month": [43.9, 441, *ZEROS],
            "year": [490.4, 0],
        },
    ),
}
# 8 Dec: heating and total unchanged since 4 Dec, timestamps current.
DEC_8 = {
    "heating": ("2026-12-08T09:00:00Z", {"day": DEC_4["heating"][1]["day"]}),
    "dhw": ("2026-12-08T09:00:00Z", {"day": [1.8, 5.3, 3.1, 3.2, 3.6, 2.7, 4.7, 3.4]}),
    "total": ("2026-12-08T09:00:00Z", {"day": DEC_4["total"][1]["day"]}),
}
COOLING_ZERO = feature(
    "heating.power.consumption.summary.cooling",
    {key: num(0, "kilowattHour") for key in ("currentDay", "lastSevenDays", "currentMonth", "lastMonth")},
)


def _arr(values: list[float]) -> dict:
    return {"type": "array", "value": list(values), "unit": "kilowattHour"}


def _features(data: dict, *extra: dict) -> dict[str, dict]:
    out = {
        f"heating.power.consumption.{circuit}": feature(
            f"heating.power.consumption.{circuit}",
            {period: _arr(values) for period, values in arrays.items()},
            timestamp=ts,
        )
        for circuit, (ts, arrays) in data.items()
    }
    out.update({f["feature"]: f for f in extra})
    return out


def _day(circuit: str) -> tuple[str, str]:
    return (f"heating.power.consumption.{circuit}", "day")


def test_current_arrays_add_up() -> None:
    """Closed periods: total = heating + dhw, also on 3 Dec at 13:49 and 4 Dec."""
    for data in (DEC_3, DEC_4):
        features = _features(data, COOLING_ZERO)
        assert [adds_up(features, p) for p in ("day", "week", "month")] == [True, True, True]
        assert adds_up(features, "year") is None  # only zeros to compare (no 2025 yet)


def test_frozen_arrays_of_8_dec_do_not_add_up() -> None:
    """7 Dec: total 11.1, heating 8.4, hot water 5.3; 11.1 != 13.7."""
    features = _features(DEC_8, COOLING_ZERO)
    assert adds_up(features, "day") is False
    # Without history the sum proves nothing: some devices never add up.
    status = ArrayCheck().update("dev", features)
    assert {status[_day(c)] for c in ("heating", "dhw", "total")} == {UNVERIFIED}


def test_sum_counts_once_it_added_up_before() -> None:
    """3 Dec added up; on 8 Dec (Home Assistant off in between) it does not.

    The sum cannot tell which array is wrong: all three are distrusted.
    """
    check = ArrayCheck()
    check.update("dev", _features(DEC_3))
    status = check.update("dev", _features(DEC_8))
    assert {status[_day(c)] for c in ("heating", "dhw", "total")} == {INCONSISTENT}
    # Seen through 4 Dec, the frozen arrays are found and hot water stays.
    check = ArrayCheck()
    for data in (DEC_3, DEC_4, DEC_8):
        status = check.update("dev", _features(data))
    assert status[_day("heating")] == FROZEN and status[_day("total")] == FROZEN
    assert status[_day("dhw")] == OK


def test_devices_that_never_add_up_are_not_blocked() -> None:
    """PyViCare's test dumps of a Vitocal 222-S and a two-circuit Vitocal 250-A."""
    vitocal_222s = {
        "heating": (
            "2025-10-05T16:25:22Z",
            {
                "day": [0, 2.1, 0.8, 1.5, 1.9, 2.4, 1.6, 1.4],
                "month": [12.6, 4.4, 0, 3.9, 48.1, 88.8, 197.6, 316.3, 343.8, 266.9, 206.4, 72.4, 17.1],
            },
        ),
        "dhw": (
            "2025-10-05T16:25:22Z",
            {
                "day": [0, 0, 2.6, 2.9, 2.7, 1.6, 2.6, 1.5],
                "month": [5.5, 52.9, 45.7, 39.5, 52.9, 59.5, 57.8, 76.2, 74.1, 74.6, 70.5, 114.4, 64.3],
            },
        ),
        "total": (
            "2025-10-05T16:25:22Z",
            {
                "day": [0, 4.7, 2.3, 3, 3.4, 4.4, 3.9, 1.4],
                "month": [61.2, 50.1, 39.5, 56.8, 107.6, 146.6, 273.8, 390.4, 418.4, 337.4, 320.8, 136.7, 80.8],
            },
        ),
    }
    two_circuits = {
        "heating": (
            "2026-09-29T02:10:33Z",
            {"day": [0, 0.4, 1, 1.4, 1.2, 2.6, 1.2, 1.4], "week": [0.4, 9.6, 1.8, 0.7, 0, 0, 0, 0, 0]},
        ),
        "dhw": (
            "2026-09-29T02:10:33Z",
            {"day": [0, 2.9, 3, 4.8, 2.6, 2.6, 3.9, 2.5], "week": [13.3, 20.3, 12.4, 0, 0, 0, 0, 0]},
        ),
        "total": (
            "2026-09-29T02:10:33Z",
            {"day": [0, 5.5, 4.2, 6.2, 3.4, 3.2, 4.7, 2.9], "week": [19.3, 22.1, 13.1, 0, 0, 0, 0, 0]},
        ),
    }
    for data, periods in ((vitocal_222s, ("day", "month")), (two_circuits, ("day", "week"))):
        features = _features(data)
        assert [adds_up(features, p) for p in periods] == [False, False]
        check = ArrayCheck()
        for _ in range(2):
            assert INCONSISTENT not in check.update("dev", features).values()


def test_zeros_alone_do_not_count_as_adding_up() -> None:
    """A new device: closed periods all zero, then values that never add up."""
    check = ArrayCheck()
    new = {c: ("2026-09-01T10:00:00Z", {"day": [0.5, 0, 0, 0, 0, 0, 0, 0]}) for c in ("heating", "dhw")}
    new["total"] = ("2026-09-01T10:00:00Z", {"day": [1.0, 0, 0, 0, 0, 0, 0, 0]})
    assert adds_up(_features(new), "day") is None
    check.update("dev", _features(new))
    later = {**new, "total": ("2026-09-02T10:00:00Z", {"day": [0.2, 3.0, 0, 0, 0, 0, 0, 0]})}
    later["heating"] = ("2026-09-02T10:00:00Z", {"day": [0.1, 0.5, 0, 0, 0, 0, 0, 0]})
    later["dhw"] = ("2026-09-02T10:00:00Z", {"day": [0.1, 0.5, 0, 0, 0, 0, 0, 0]})
    assert adds_up(_features(later), "day") is False
    assert INCONSISTENT not in check.update("dev", _features(later)).values()


def test_array_that_does_not_move_on_is_frozen() -> None:
    check = ArrayCheck()
    first = check.update("dev", _features(DEC_4))
    assert {first[_day(c)] for c in ("heating", "dhw", "total")} == {UNVERIFIED}
    status = check.update("dev", _features(DEC_8))
    assert status[_day("heating")] == FROZEN
    assert status[_day("total")] == FROZEN
    # Hot water moved on; the sum says nothing while the total is frozen.
    assert status[_day("dhw")] == OK
    # ... and stays frozen while nothing changes.
    again = check.update("dev", _features(DEC_8))
    assert again[_day("total")] == FROZEN and again[_day("dhw")] == OK


def test_healthy_shift_at_midnight() -> None:
    """3 Dec -> 4 Dec: the day arrays moved on, the week did not have to.

    The heating and total month arrays had already stopped on 4 Dec: Nov +
    Dec no longer add up to the year (365.4 vs 369.1 kWh), while they did on
    3 Dec. Both changed since the last poll, so neither is trusted.
    """
    check = ArrayCheck()
    check.update("dev", _features(DEC_3))
    status = check.update("dev", _features(DEC_4))
    closed = {key: value for key, value in status.items() if "[" not in key[1]}
    assert len(closed) == 12  # 3 circuits x day/week/month/year
    # Today already broke on 4 Dec: total 0.4 kWh, hot water alone 1.8.
    assert status[("heating.power.consumption.total", "day[0]")] == IMPLAUSIBLE
    for (name, period), value in closed.items():
        if period == "day":
            assert value == OK
        elif period in ("month", "year") and not name.endswith("dhw"):
            assert value == INCONSISTENT
        else:
            assert value == UNVERIFIED


def test_frozen_until_it_moves_again() -> None:
    check = ArrayCheck()
    check.update("dev", _features(DEC_4))
    assert check.update("dev", _features(DEC_8))[_day("total")] == FROZEN
    moved = {**DEC_8, "total": ("2026-12-08T10:00:00Z", {"day": [0.9, 17.2, 14.7, 12.8, 11.5, 11.1, 15.2, 17.2]})}
    assert check.update("dev", _features(moved))[_day("total")] == OK


def test_running_value_alone_is_no_evidence() -> None:
    """Only a change of the closed periods shows the array moved into today."""
    check = ArrayCheck()
    check.update("dev", _features(DEC_4))
    later = {**DEC_4, "heating": ("2026-12-04T12:10:00Z", {"day": [0.9, *DEC_4["heating"][1]["day"][1:]]})}
    assert check.update("dev", _features(later))[_day("heating")] == UNVERIFIED


def test_timestamp_ahead_of_the_shift() -> None:
    """Right after midnight the timestamp may move on before the array does."""
    check = ArrayCheck()
    check.update("dev", _features(DEC_3))
    early = {**DEC_3, "total": ("2026-12-04T00:00:05Z", DEC_3["total"][1])}
    assert check.update("dev", _features(early))[_day("total")] == FROZEN
    assert check.update("dev", _features(DEC_4))[_day("total")] == OK


def test_month_and_year_are_checked_at_their_change() -> None:
    """A month array still showing Nov as the month before on 1 Jan is frozen."""
    check = ArrayCheck()
    check.update("dev", _features(DEC_4))
    january = {
        circuit: ("2027-01-01T10:00:00Z", {"month": arrays["month"], "year": arrays["year"]})
        for circuit, (_, arrays) in DEC_4.items()
    }
    status = check.update("dev", _features(january))
    assert status[("heating.power.consumption.total", "month")] == FROZEN
    assert status[("heating.power.consumption.total", "year")] == FROZEN
    december = {"heating": (300.0, 700.0), "dhw": (100.0, 200.0), "total": (400.0, 900.0)}
    moved = {
        circuit: (
            "2027-01-01T11:00:00Z",
            {
                "month": [0.5, december[circuit][0], *arrays["month"][1:-1]],
                "year": [0.5, december[circuit][1]],
            },
        )
        for circuit, (_, arrays) in DEC_4.items()
    }
    status = check.update("dev", _features(moved))
    assert status[("heating.power.consumption.total", "month")] == OK
    assert status[("heating.power.consumption.total", "year")] == OK


def test_equal_days_are_never_frozen() -> None:
    """Heating in summer: all zeros look the same before and after the shift."""
    check = ArrayCheck()
    zeros = {"heating": ("2026-07-01T10:00:00Z", {"day": [0] * 8})}
    check.update("dev", _features(zeros))
    status = check.update("dev", _features({"heating": ("2026-07-02T10:00:00Z", {"day": [0] * 8})}))
    assert status[_day("heating")] == UNVERIFIED


def test_gas_boiler_with_the_same_value_every_day() -> None:
    """Vitodens 300-W (PyViCare test data): 0.1 kWh auxiliary power a day.

    At midnight the shifted array equals the one before; it is not frozen,
    and the import may write once the running day changes.
    """
    check = ArrayCheck()
    day = [0, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1]
    total = {"total": ("2026-07-18T22:06:49Z", {"day": day})}
    check.update("dev", _features(total))
    status = check.update("dev", _features({"total": ("2026-07-19T05:00:00Z", {"day": day})}))
    assert status[_day("total")] == UNVERIFIED
    later = {"total": ("2026-07-19T15:00:00Z", {"day": [0.1, *day[1:]]})}
    assert check.update("dev", _features(later))[_day("total")] == OK


def test_unchanged_year_with_more_than_last_year_is_frozen() -> None:
    """[369.1, 0] cannot be the shift of [369.1, 0]: 369.1 would be at index 1."""
    check = ArrayCheck()
    check.update("dev", _features({"total": ("2026-12-31T10:00:00Z", {"year": [369.1, 0]})}))
    status = check.update("dev", _features({"total": ("2027-01-01T10:00:00Z", {"year": [369.1, 0]})}))
    assert status[("heating.power.consumption.total", "year")] == FROZEN
    # [5, 10] could be a shift (10 kWh by New Year's Eve, 5 kWh since): not frozen.
    check = ArrayCheck()
    check.update("dev", _features({"total": ("2026-12-31T10:00:00Z", {"year": [5.0, 10.0]})}))
    status = check.update("dev", _features({"total": ("2027-01-01T10:00:00Z", {"year": [5.0, 10.0]})}))
    assert status[("heating.power.consumption.total", "year")] == UNVERIFIED


def test_devices_are_tracked_separately() -> None:
    check = ArrayCheck()
    check.update("a", _features(DEC_3))
    assert check.update("b", _features(DEC_8))[_day("dhw")] == UNVERIFIED
    assert check.update("a", _features(DEC_8))[_day("dhw")] == INCONSISTENT


def test_state_survives_a_restart() -> None:
    check = ArrayCheck()
    check.update("dev", _features(DEC_4))
    assert check.dirty
    assert check.dump()["adds_up"] == [
        "dev|day",
        # Heating and total months stopped adding up to the year on 4 Dec.
        "dev|heating.power.consumption.dhw|day>week",
        "dev|heating.power.consumption.dhw|month>year",
        "dev|heating.power.consumption.heating|day>week",
        "dev|heating.power.consumption.total|day>week",
        "dev|month",
        "dev|week",
    ]
    restored = ArrayCheck()
    restored.load(check.dump())
    status = restored.update("dev", _features(DEC_8))
    assert status[_day("total")] == FROZEN and status[_day("dhw")] == OK
    # Only the sum remembered (arrays of another day): still distrusted.
    restored = ArrayCheck()
    restored.load({"adds_up": ["dev|day"]})
    assert restored.update("dev", _features(DEC_8))[_day("dhw")] == INCONSISTENT


def test_malformed_state_is_ignored() -> None:
    check = ArrayCheck()
    for data in (
        None,
        [],
        {"arrays": []},
        {"arrays": {"x": {"label": "2026-12-04"}}},
        {"arrays": {"y": 3}},
        {"adds_up": "dev|day"},
    ):
        check.load(data)
    assert check.dump() == {"arrays": {}, "adds_up": []}


def test_disabled_or_missing_features_are_skipped() -> None:
    features = _features(DEC_4)
    features["heating.power.consumption.dhw"]["isEnabled"] = False
    del features["heating.power.consumption.heating"]["timestamp"]
    status = ArrayCheck().update("dev", features)
    periods = ("day", "week", "month", "year")
    assert set(status) == {
        ("heating.power.consumption.total", p) for p in (*periods, *(f"{p}[0]" for p in periods))
    }
    assert status[("heating.power.consumption.total", "day[0]")] == UNVERIFIED
    assert adds_up(features, "day") is None


def test_parts_from_different_days_are_not_compared() -> None:
    """Right after midnight one feature may still show yesterday."""
    mixed = {**DEC_8, "heating": DEC_3["heating"]}
    assert adds_up(_features(mixed), "day") is None


def test_cooling_array_is_part_of_the_total() -> None:
    """Like the Vitocal 151-A in PyViCare's test data: total = heating + dhw + cooling."""
    data = {
        "heating": ("2023-08-25T19:12:31Z", {"day": [0] * 8}),
        "dhw": ("2023-08-25T19:12:31Z", {"day": [0.8, 0, 0, 0, 0, 0.8, 0, 0]}),
        "total": ("2023-08-25T19:12:31Z", {"day": [0.8, 0, 2.1, 0, 0, 0.8, 0, 0]}),
    }
    cooling = {"cooling": ("2023-08-25T19:12:31Z", {"day": [0, 0, 2.1, 0, 0, 0, 0, 0]})}
    assert adds_up(_features({**data, **cooling}), "day") is True
    assert adds_up(_features(data), "day") is False
    # Cooling in the summary but no cooling array: a higher total is fine,
    # a lower one is still wrong.
    cooled = feature("heating.power.consumption.summary.cooling", {"lastSevenDays": num(2.1, "kilowattHour")})
    assert adds_up(_features(data, cooled), "day") is True
    lower = {**data, "total": ("2023-08-25T19:12:31Z", {"day": [0.8, 0, 0, 0, 0, 0.1, 0, 0]})}
    assert adds_up(_features(lower, cooled), "day") is False


def test_rounding_and_gaps_are_tolerated() -> None:
    data = {
        "heating": ("2026-12-04T11:00:00Z", {"day": [0.4, 8.4, None, 10.0]}),
        "dhw": ("2026-12-04T11:00:00Z", {"day": [1.8, 2.7, 4.7]}),
        "total": ("2026-12-04T11:00:00Z", {"day": [0.4, 11.2, 99.0, 12.0, 30.0]}),
    }
    # 11.2 vs 11.1 is rounding; 99.0 has no heating value; index 3 is not in every array
    assert adds_up(_features(data), "day") is True


# 10 Dec (Dirk's comment): heating and total still show the day, week and
# month arrays of 4 Dec, only their year arrays go on. Hot water is live.
DEC_10 = {
    "heating": ("2026-12-10T14:27:11.987Z", {**DEC_4["heating"][1], "year": [432.2, 0]}),
    "dhw": (
        "2026-12-10T14:16:16.497Z",
        {
            "day": [2.7, 3.1, 4.5, 5.3, 3.1, 3.2, 3.6, 2.7],
            "week": [15.6, 26.2, 33.3, 22.8, 27.7, 19.4],
            "month": [36.3, 108.7, *ZEROS],
            "year": [145, 0],
        },
    ),
    "total": ("2026-12-10T14:27:11.987Z", {**DEC_4["total"][1], "year": [577.2, 0]}),
}
T0 = datetime(2026, 12, 3, 14, tzinfo=timezone.utc)


def _at(when: datetime):
    return patch("custom_components.vicare_extras.power_check._now", return_value=when)


def _with_year(data: dict, circuit: str, year: float, ts: str) -> dict:
    arrays = data[circuit][1]
    return {**data, circuit: (ts, {**arrays, "year": [year, *arrays["year"][1:]]})}


def test_roll_up_of_dirks_arrays() -> None:
    """Days of the running week add up to week[0], months of the year to year[0]."""
    for data in (DEC_3, DEC_10):
        features = _features(data)
        assert rolls_up(features["heating.power.consumption.dhw"], "day", "week")
        assert rolls_up(features["heating.power.consumption.dhw"], "month", "year")
    features = _features(DEC_3)
    for circuit in ("heating", "total"):
        assert rolls_up(features[f"heating.power.consumption.{circuit}"], "day", "week")
        assert rolls_up(features[f"heating.power.consumption.{circuit}"], "month", "year")
    features = _features(DEC_10)
    for circuit in ("heating", "total"):
        assert rolls_up(features[f"heating.power.consumption.{circuit}"], "day", "week") is False
        assert rolls_up(features[f"heating.power.consumption.{circuit}"], "month", "year") is False


def test_live_year_is_trusted_stuck_month_is_not() -> None:
    check = ArrayCheck()
    with _at(T0):
        check.update("dev", _features(DEC_3))
    with _at(T0 + timedelta(days=7)):
        status = check.update("dev", _features(DEC_10))
    month, year = ("heating.power.consumption.heating", "month"), ("heating.power.consumption.heating", "year")
    # Both changed since 3 Dec: either could be the wrong one.
    assert status[month] == status[year] == INCONSISTENT
    # A day later only the year has moved.
    later = _with_year(DEC_10, "heating", 440.0, "2026-12-11T14:00:00Z")
    later = {**later, "total": ("2026-12-11T14:00:00Z", later["total"][1])}
    with _at(T0 + timedelta(days=8, hours=1)):
        status = check.update("dev", _features(later))
    assert status[month] == INCONSISTENT
    assert status[year] == UNVERIFIED
    assert status[("heating.power.consumption.dhw", "month")] == UNVERIFIED
    assert status[("heating.power.consumption.dhw", "day")] != INCONSISTENT


def test_roll_up_only_after_it_rolled_up_before() -> None:
    """Without a remembered roll-up a mismatch says nothing (Dirk on 1.4.2)."""
    check = ArrayCheck()
    status = check.update("dev", _features(DEC_10))
    assert INCONSISTENT not in status.values()
    assert "dev|heating.power.consumption.dhw|month>year" in check.dump()["adds_up"]
    assert "dev|heating.power.consumption.heating|month>year" not in check.dump()["adds_up"]


def test_roll_up_ignores_zeros_and_short_arrays() -> None:
    zero = feature(
        "heating.power.consumption.heating",
        {"day": _arr([0] * 8), "week": _arr([0] * 5), "month": _arr([0] * 13), "year": _arr([0, 0])},
        timestamp="2026-07-16T10:00:00Z",
    )
    assert rolls_up(zero, "day", "week") is None and rolls_up(zero, "month", "year") is None
    short = feature(
        "heating.power.consumption.heating",
        {"month": _arr([1.0, 2.0]), "year": _arr([3.0, 0])},
        timestamp="2026-07-16T10:00:00Z",
    )
    assert rolls_up(short, "month", "year") is None


def test_a_day_array_that_moved_on_is_not_blocked_by_a_wrong_week() -> None:
    """The week keeps changing but stays wrong; the day shifted correctly."""
    check = ArrayCheck()
    with _at(T0):
        check.update("dev", _features(DEC_3))
    arrays = DEC_4["heating"][1]
    wrong_week = {**DEC_4, "heating": (DEC_4["heating"][0], {**arrays, "week": [50.0, *arrays["week"][1:]]})}
    with _at(T0 + timedelta(days=1)):
        status = check.update("dev", _features(wrong_week))
    assert status[_day("heating")] == OK
    assert status[("heating.power.consumption.heating", "week")] == INCONSISTENT


def _month_year(ts: str, month: list[float], year: float) -> dict:
    return {"heating": (ts, {"month": [*month, *[0] * (13 - len(month))], "year": [year, 0]})}


def test_a_month_that_shifted_and_stopped_is_not_trusted() -> None:
    """CodeRabbit on #40: OK lasts the whole month, the month may stop later."""
    check = ArrayCheck()
    month, year = ("heating.power.consumption.heating", "month"), ("heating.power.consumption.heating", "year")
    with _at(T0):
        check.update("dev", _features(_month_year("2026-11-30T12:00:00Z", [30, 20], 50)))
    with _at(T0 + timedelta(days=1)):
        assert check.update("dev", _features(_month_year("2026-12-01T12:00:00Z", [1, 30, 20], 51)))[month] == OK
    with _at(T0 + timedelta(days=2)):
        check.update("dev", _features(_month_year("2026-12-02T12:00:00Z", [2, 30, 20], 52)))
    with _at(T0 + timedelta(days=4)):
        status = check.update("dev", _features(_month_year("2026-12-04T12:00:00Z", [2, 30, 20], 60)))
    assert status[month] == INCONSISTENT
    assert status[year] == UNVERIFIED
