"""Plausibility of the running period (index 0) of the electricity arrays.

Made-up numbers in the pattern seen on a Vitocal 250-A (issue #28): the
closed days add up, but today's heating and total stay low while hot water
and the heat produced go on.
"""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.power_check import (
    IMPLAUSIBLE,
    OK,
    UNVERIFIED,
    ArrayCheck,
    running_adds_up,
    running_cop_plausible,
)

from .common import feature, num

NOON = "2026-03-10T12:00:00Z"
MORNING = "2026-03-10T08:00:00Z"
# Closed days: total = heating + hot water.
HEATING = [8.0, 9.0, 7.5, 10.0]
DHW = [2.0, 2.5, 1.5, 3.0]
TOTAL = [10.0, 11.5, 9.0, 13.0]
CIRCUITS = ("heating", "dhw", "total")


def _power(circuit: str, today: float, closed: list[float], ts: str = NOON) -> dict:
    return feature(
        f"heating.power.consumption.{circuit}",
        {"day": {"type": "array", "value": [today, *closed], "unit": "kilowattHour"}},
        timestamp=ts,
    )


def _heat(circuit: str, today: float, ts: str = MORNING) -> dict:
    return feature(
        f"heating.heat.production.summary.{circuit}",
        {"currentDay": num(today, "kilowattHour"), "lastSevenDays": num(today * 7, "kilowattHour")},
        timestamp=ts,
    )


def _features(heating: float, dhw: float, total: float, *extra: dict) -> dict[str, dict]:
    parts = (
        _power("heating", heating, HEATING),
        _power("dhw", dhw, DHW),
        _power("total", total, TOTAL),
        *extra,
    )
    return {f["feature"]: f for f in parts}


def _today(status: dict, circuit: str) -> str:
    return status[(f"heating.power.consumption.{circuit}", "day[0]")]


def test_total_without_hot_water_is_implausible() -> None:
    status = ArrayCheck().update("dev", _features(3.0, 1.5, 3.0))
    assert {_today(status, c) for c in CIRCUITS} == {IMPLAUSIBLE}
    # The closed days are not affected.
    assert {status[(f"heating.power.consumption.{c}", "day")] for c in CIRCUITS} == {UNVERIFIED}


def test_impossible_cop_is_implausible() -> None:
    """30 kWh of heat from 1 kWh of electricity; hot water has too little heat to judge."""
    features = _features(1.0, 1.5, 2.5, _heat("heating", 30.0), _heat("dhw", 4.0))
    assert running_cop_plausible(features, "heating") is False
    assert running_cop_plausible(features, "dhw") is None
    status = ArrayCheck().update("dev", features)
    assert _today(status, "heating") == IMPLAUSIBLE
    assert _today(status, "dhw") == OK  # the sum still fits
    assert _today(status, "total") == OK


def test_little_heat_after_midnight_is_not_implausible() -> None:
    early = "2026-03-10T00:20:00Z"
    features = {
        f["feature"]: f
        for f in (
            _power("heating", 0.0, HEATING, early),
            _power("dhw", 0.0, DHW, early),
            _power("total", 0.0, TOTAL, early),
            _heat("heating", 2.5, "2026-03-10T00:15:00Z"),
        )
    }
    assert running_cop_plausible(features, "heating") is None
    status = ArrayCheck().update("dev", features)
    assert IMPLAUSIBLE not in {_today(status, c) for c in CIRCUITS}


def test_normal_day_is_ok() -> None:
    features = _features(5.0, 1.5, 6.5, _heat("heating", 20.0), _heat("dhw", 5.5))
    status = ArrayCheck().update("dev", features)
    assert {_today(status, c) for c in CIRCUITS} == {OK}


def test_ok_again_once_it_fits() -> None:
    check = ArrayCheck()
    status = check.update("dev", _features(1.0, 1.5, 1.0, _heat("heating", 25.0)))
    assert {_today(status, c) for c in CIRCUITS} == {IMPLAUSIBLE}
    status = check.update("dev", _features(5.5, 1.5, 7.0, _heat("heating", 25.0)))
    assert {_today(status, c) for c in CIRCUITS} == {OK}


def test_closed_days_stay_ok_while_today_is_implausible() -> None:
    """Seen moving on into today, the day arrays stay ok for the import."""
    check = ArrayCheck()
    yesterday = "2026-03-09T21:00:00Z"
    check.update(
        "dev",
        {
            f["feature"]: f
            for f in (
                _power("heating", HEATING[0], HEATING[1:] + [6.0], yesterday),
                _power("dhw", DHW[0], DHW[1:] + [2.0], yesterday),
                _power("total", TOTAL[0], TOTAL[1:] + [8.0], yesterday),
            )
        },
    )
    status = check.update("dev", _features(1.0, 1.5, 1.0, _heat("heating", 25.0)))
    assert {status[(f"heating.power.consumption.{c}", "day")] for c in CIRCUITS} == {OK}
    assert {_today(status, c) for c in CIRCUITS} == {IMPLAUSIBLE}


def test_what_is_not_judged() -> None:
    # Total older than a part: it may not have caught up yet.
    features = _features(3.0, 1.5, 3.0)
    features["heating.power.consumption.total"]["timestamp"] = MORNING
    assert running_adds_up(features, "day") is None
    # Electricity older than the heat: same.
    features = _features(1.0, 1.5, 2.5, _heat("heating", 30.0, "2026-03-10T13:00:00Z"))
    assert running_cop_plausible(features, "heating") is None
    # Heat of another day.
    features = _features(1.0, 1.5, 2.5, _heat("heating", 30.0, "2026-03-09T08:00:00Z"))
    assert running_cop_plausible(features, "heating") is None
    # A gas boiler's electricity is only the auxiliary power.
    gas = feature("heating.gas.consumption.summary.heating", {"currentDay": num(3, "cubicMeter")})
    status = ArrayCheck().update("dev", _features(0.2, 0.0, 0.2, _heat("heating", 30.0), gas))
    assert _today(status, "heating") == OK
    # A device whose closed days never added up gets no sum check.
    features = _features(3.0, 1.5, 3.0)
    features["heating.power.consumption.total"]["properties"]["day"]["value"] = [3.0, 99.0, 99.0, 99.0, 99.0]
    status = ArrayCheck().update("dev", features)
    assert {_today(status, c) for c in CIRCUITS} == {UNVERIFIED}


def test_a_timestamp_without_time_zone_is_local() -> None:
    features = _features(1, 1, 2)
    features["heating.power.consumption.total"]["timestamp"] = NOON[:19]
    assert running_adds_up(features, "day") is True


def test_the_repeated_hour_when_summer_time_ends() -> None:
    """02:50 summer time is before 02:05 winter time: total has not caught up yet."""
    features = _features(3.0, 1.5, 3.0)
    for name, feat in features.items():
        feat["timestamp"] = "2026-10-25T00:50:00Z" if name.endswith("total") else "2026-10-25T01:05:00Z"
    with patch.object(dt_util, "DEFAULT_TIME_ZONE", dt_util.get_time_zone("Europe/Berlin")):
        assert running_adds_up(features, "day") is None
