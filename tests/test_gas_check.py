"""Frozen and inconsistent gas arrays (issue #49), and what must not be called that."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import patch

import pytest

from custom_components.vicare_extras.power_check import (
    FROZEN,
    GAS,
    GAS_PREFIX,
    INCONSISTENT,
    OK,
    UNVERIFIED,
    ArrayCheck,
    adds_up,
    period_anchor,
    rolls_up,
)

from .common import feature
from .gas_dumps import DUMPS, arrays, dump

CIRCUITS = ("heating", "dhw", "total")
# Made-up m³ in the structure of a newer boiler, Tuesday 10 March.
TODAY = {
    "heating": {
        "day": [2.0, 5.0, 6.0, 4.5, 5.5],
        "week": [7.0, 36.0, 41.0],
        "month": [51.0, 160.0, 190.0],
        "year": [401.0, 1200.0],
    },
    "dhw": {
        "day": [0.5, 1.0, 1.5, 0.5, 1.0],
        "week": [1.5, 7.5, 8.0],
        "month": [10.0, 30.0, 31.0],
        "year": [71.0, 350.0],
    },
    "total": {
        "day": [2.5, 6.0, 7.5, 5.0, 6.5],
        "week": [8.5, 43.5, 49.0],
        "month": [61.0, 190.0, 221.0],
        "year": [472.0, 1550.0],
    },
}


def _features(data: dict[str, dict[str, list]], ts: str = "2026-03-10T11:00:00Z", *extra: dict) -> dict[str, dict]:
    parts = [
        feature(
            GAS_PREFIX + circuit,
            {p: {"type": "array", "value": list(v), "unit": "cubicMeter"} for p, v in values.items()},
            timestamp=ts,
        )
        for circuit, values in data.items()
    ]
    return {f["feature"]: f for f in (*parts, *extra)}


def _changed(circuit: str, period: str, values: list) -> dict[str, dict[str, list]]:
    data = copy.deepcopy(TODAY)
    data[circuit][period] = values
    return data


def _day(circuit: str) -> tuple[str, str]:
    return (GAS_PREFIX + circuit, "day")


def _next_day(circuit: str, today: float) -> list[float]:
    """The day array after midnight: one place further on, the last day gone."""
    return [today, *TODAY[circuit]["day"][:-1]]


def _at(when: datetime):
    return patch("custom_components.vicare_extras.power_check._now", return_value=when)


# ---------------------------------------------------------------- frozen


def test_array_that_does_not_move_on_is_frozen() -> None:
    check = ArrayCheck()
    assert set(check.update("dev", _features(TODAY)).values()) == {UNVERIFIED}
    later = "2026-03-11T06:00:00Z"
    status = check.update("dev", _features({c: {"day": TODAY[c]["day"]} for c in CIRCUITS}, later))
    assert {status[_day(c)] for c in CIRCUITS} == {FROZEN}
    moved = {c: {"day": _next_day(c, 0.5)} for c in CIRCUITS}
    status = check.update("dev", _features(moved, "2026-03-11T07:00:00Z"))
    assert {status[_day(c)] for c in CIRCUITS} == {OK}


def test_one_frozen_array_does_not_distrust_the_others() -> None:
    check = ArrayCheck()
    check.update("dev", _features(TODAY))
    data = {c: {"day": _next_day(c, 0.5)} for c in ("heating", "dhw")} | {"total": {"day": TODAY["total"]["day"]}}
    status = check.update("dev", _features(data, "2026-03-11T07:00:00Z"))
    assert (status[_day("heating")], status[_day("dhw")], status[_day("total")]) == (OK, OK, FROZEN)


def test_no_heating_in_summer_is_not_frozen() -> None:
    check = ArrayCheck()
    zeros = {"heating": {"day": [0] * 8}, "dhw": {"day": [0.5, 1, 2, 1]}, "total": {"day": [0.5, 1, 2, 1]}}
    check.update("dev", _features(zeros, "2026-07-01T10:00:00Z"))
    status = check.update("dev", _features({"heating": zeros["heating"]}, "2026-07-02T10:00:00Z"))
    assert status[_day("heating")] == UNVERIFIED


# ---------------------------------------------------------- total = parts


def test_closed_day_that_no_longer_adds_up() -> None:
    wrong = _features(_changed("total", "day", [2.5, 9.0, 7.5, 5.0, 6.5]))
    # Without an earlier match it proves nothing: some devices never add up.
    assert INCONSISTENT not in ArrayCheck().update("dev", wrong).values()
    check = ArrayCheck()
    check.update("dev", _features(TODAY))
    status = check.update("dev", wrong)
    assert {status[_day(c)] for c in CIRCUITS} == {INCONSISTENT}
    assert INCONSISTENT not in {v for (_, period), v in status.items() if period != "day"}


def test_gas_and_electricity_remember_their_sums_separately() -> None:
    """The state saved by 1.4.6 is about electricity only and stays valid."""
    check = ArrayCheck()
    check.load({"arrays": {}, "adds_up": ["dev|day"]})
    wrong = _features(_changed("total", "day", [2.5, 9.0, 7.5, 5.0, 6.5]))
    assert INCONSISTENT not in check.update("dev", wrong).values()
    check.update("dev", _features(TODAY))
    assert check.dump()["adds_up"] == [
        "dev|day",
        "dev|gas|day",
        "dev|gas|month",
        "dev|gas|week",
        "dev|gas|year",
        *(f"dev|{GAS_PREFIX}{c}|{pair}" for c in ("dhw", "heating", "total") for pair in ("day>week", "month>year")),
    ]


def test_fuel_cell_gas_is_only_in_the_total() -> None:
    """A Vitovalor: while the fuel cell is off total = heating + hot water."""
    fuel_cell = feature("heating.fuelCell.statistics", {})
    running = _changed("total", "day", [2.5, 11.0, 12.5, 5.0, 6.5])
    for extra, expected in (
        # The closed days of the total changed, so it counts as moved on today.
        ((fuel_cell,), (UNVERIFIED, UNVERIFIED, OK)),
        ((), (INCONSISTENT,) * 3),
    ):
        check = ArrayCheck()
        check.update("dev", _features(TODAY, "2026-03-10T11:00:00Z", *extra))
        status = check.update("dev", _features(running, "2026-03-10T12:00:00Z", *extra))
        assert tuple(status[_day(c)] for c in CIRCUITS) == expected
    # A total below heating + hot water is wrong in any case.
    below = _changed("total", "day", [2.5, 3.0, 7.5, 5.0, 6.5])
    assert adds_up(_features(below, "2026-03-10T12:00:00Z", fuel_cell), "day", GAS) is False
    # With an array of its own the fuel cell is one more part.
    cell = {**running, "fuelCell": {"day": [0, 5.0, 5.0, 0, 0]}}
    assert adds_up(_features(cell), "day", GAS) is True


# -------------------------------------------------------------- roll-ups


def test_month_that_stopped_is_found_by_the_year() -> None:
    """The year goes on; after more than two days' gas the month is not trusted."""
    start = datetime(2026, 3, 10, 11, tzinfo=timezone.utc)
    month, year = (GAS_PREFIX + "heating", "month"), (GAS_PREFIX + "heating", "year")
    check = ArrayCheck()
    with _at(start):
        check.update("dev", _features(TODAY))
    for days, total, expected in ((1, 407.0, UNVERIFIED), (4, 425.0, INCONSISTENT)):
        data = {"heating": {**TODAY["heating"], "year": [total, 1200.0]}}
        del data["heating"]["week"]
        data["heating"]["day"] = [1.0, 6.0, 6.0, 5.0, 5.0]
        when = start + timedelta(days=days)
        with _at(when):
            status = check.update("dev", _features(data, when.isoformat()))
        assert status[month] == expected
        assert status[year] == UNVERIFIED


def test_week_read_before_the_days_is_not_judged() -> None:
    """Older boilers read the week once a day; only a week ahead of its days counts."""
    heating = _features(_changed("heating", "week", [5.0, 36.0, 41.0]))[GAS_PREFIX + "heating"]
    assert rolls_up(heating, "day", "week", GAS) is None
    ahead = _features(_changed("heating", "week", [30.0, 36.0, 41.0]))[GAS_PREFIX + "heating"]
    assert rolls_up(ahead, "day", "week", GAS) is False
    assert rolls_up(_features(TODAY)[GAS_PREFIX + "heating"], "day", "week", GAS) is True


# -------------------------------------------------- healthy real devices


def _in_sync(features: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The same device with week and year just read: they add up and are remembered."""
    features = copy.deepcopy(features)
    for circuit, props in arrays(features).items():
        anchor = period_anchor(features[GAS_PREFIX + circuit])
        props["week"]["value"][0] = sum(props["day"]["value"][: anchor.weekday() + 1])
        props["year"]["value"][0] = sum(props["month"]["value"][: anchor.month])
    return features


@pytest.mark.parametrize("name", DUMPS)
def test_healthy_devices_are_never_inconsistent(name: str) -> None:
    """Read in sync once, then as dumped, then with a day's gas in one array only."""
    features = dump(name)
    check = ArrayCheck()
    check.update("dev", _in_sync(features))
    assert INCONSISTENT not in check.update("dev", features).values()
    for period in ("day", "year"):
        later = copy.deepcopy(features)
        for props in arrays(later).values():
            props[period]["value"][0] += max(props["day"]["value"])
        assert INCONSISTENT not in check.update("dev", later).values(), period


def test_which_dumps_add_up() -> None:
    result = {name: adds_up(dump(name), "month", GAS) for name in DUMPS}
    assert result == {
        "Vitodens100NA": True,
        "Vitodens200W": True,
        "Vitodens200W_2": True,
        "Vitodens200W_B2HF": True,
        "Vitodens300W": True,
        "Vitodens300W_B3HF-19": True,
        "Vitodens333F": None,  # no total
        "Vitodens343F_B3UF": True,
        "VitovalorPT2": True,  # total above the parts: the fuel cell
    }


def test_running_period_of_gas_is_not_judged() -> None:
    """Vitodens 200-W B2HF: total of today 0.2 m³, heating alone 2.5 m³."""
    features = dump("Vitodens200W_B2HF")
    assert features[GAS_PREFIX + "total"]["properties"]["day"]["value"][0] == 0.2
    status = ArrayCheck().update("dev", features)
    assert len(status) == 12
    assert {period for _, period in status} == {"day", "week", "month", "year"}
