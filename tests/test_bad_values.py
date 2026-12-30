"""Values that are no finite numbers, or of another type than expected. All numbers are invented."""

from __future__ import annotations

import copy
from datetime import date, datetime, time, timedelta
import json
import math
from typing import Any

import pytest

from homeassistant.helpers.json import json_bytes
from homeassistant.util import dt as dt_util
from homeassistant.util.json import json_loads

from custom_components.vicare_extras.binary_sensor import ViCareExtrasBinarySensor
from custom_components.vicare_extras.coordinator import ExtrasDevice
from custom_components.vicare_extras.cost_kinds import ELECTRICITY_COSTS, GAS_COSTS
from custom_components.vicare_extras.costs import LIST, Measured
from custom_components.vicare_extras.descriptions import build_specs
from custom_components.vicare_extras.diary import Diary
from custom_components.vicare_extras.hygiene import (
    F_HYGIENE,
    F_TEMP,
    F_TRIGGER,
    HygieneDay,
    HygieneStartTime,
    HygieneSwitch,
    HygieneTemperature,
)
from custom_components.vicare_extras.power_check import OK, UNVERIFIED, ArrayCheck, is_number
from custom_components.vicare_extras.programs import HoldScheduleProgramSwitch
from custom_components.vicare_extras.sensor import ViCareExtrasSensor
from custom_components.vicare_extras.statistics_import import closed_days

from .common import FakeCoordinator, device, feature, num
from .gas_setup import consumption, local
from .test_descriptions import _all_features

TODAY = date(2026, 3, 10)
GAS_HEATING = "heating.gas.consumption.heating"
# Python reads NaN, Infinity and 1e999 in JSON; the last one is too large for a float.
NOT_FINITE = [math.nan, math.inf, -math.inf, 10**400]
WRONG = [*NOT_FINITE, "5", "text", "", [], [5], {}, {"a": 5}, True, False, None]


def _day(back: int) -> date:
    return TODAY - timedelta(days=back)


def _diary(days: list[Any], months: list[Any] | None = None, years: list[Any] | None = None) -> Diary:
    """What the diary has after one poll."""
    now = local(TODAY)
    snapshot = ExtrasDevice(
        "gw_dev", "E3 Vitodens 200", {GAS_HEATING: consumption(GAS_HEATING, now, days, months, years)}, now
    )
    snapshot.array_status = {(GAS_HEATING, period): OK for period in ("day", "month", "year")}
    diary = Diary(GAS_COSTS)
    diary.read(snapshot, TODAY)
    return diary


def _saved(diary: Diary) -> Any:
    """The diary as Home Assistant reads it from its file."""
    return json_loads(json_bytes(diary.dump()))


@pytest.mark.parametrize("bad", WRONG)
def test_only_finite_numbers_are_numbers(bad: Any) -> None:
    assert not is_number(bad)


@pytest.mark.parametrize("value", [0, 0.0, -3, -2.5, 1e300, 10**30])
def test_every_finite_number_is_one(value: float) -> None:
    assert is_number(value)


# ------------------------------------------------------------ diary


@pytest.mark.parametrize("bad", WRONG)
def test_diary_skips_a_bad_day_and_can_be_read_again(bad: Any) -> None:
    diary = _diary([0.5, 4.0, bad, 5.5], [40.0, bad, 150.0], [bad, 1200.0])
    heating = diary.devices["gw_dev"].circuits["heating"]
    assert heating.days == {_day(1): Measured(4.0, LIST), _day(3): Measured(5.5, LIST)}
    assert (heating.months, heating.years) == ({"2026-01": 150.0}, {"2025": 1200.0})
    assert heating.running_day == (TODAY, 0.5)
    assert Diary.load(_saved(diary), GAS_COSTS).dump() == diary.dump()


@pytest.mark.parametrize("value", [0, 0.0, 123456789012.5, 1e300])
def test_diary_keeps_every_finite_day(value: float) -> None:
    diary = _diary([0.5, 4.0, value, 5.5])
    assert diary.devices["gw_dev"].circuits["heating"].days[_day(2)].value == value
    assert Diary.load(_saved(diary), GAS_COSTS).dump() == diary.dump()


def test_diary_still_leaves_negative_days_out() -> None:
    assert _day(2) not in _diary([0.5, 4.0, -1.0, 5.5]).devices["gw_dev"].circuits["heating"].days


def test_a_long_list_with_few_numbers() -> None:
    days = _diary([0.5, *[math.nan] * 18, 7.0]).devices["gw_dev"].circuits["heating"].days
    assert days == {_day(19): Measured(7.0, LIST)}


@pytest.mark.parametrize("bad", [None, math.nan, math.inf, -math.inf])
def test_a_saved_diary_with_a_bad_number_loses_only_that(bad: float | None) -> None:
    """Earlier versions took them, and Home Assistant saved them as null."""
    diary = _diary([0.5, 4.0, 5.0, 5.5], [40.0, 130.0, 150.0], [320.0, 1200.0])
    data = diary.dump()
    good = json.loads(json.dumps(data))
    item = data["devices"]["gw_dev"]
    heating = item["circuits"]["heating"]
    heating["days"][_day(2).isoformat()][0] = bad
    heating["months"]["2026-01"] = bad
    heating["years"]["2025"] = bad
    heating["imported"] = {"2024-01": bad, "2024-02": 90.0}
    heating["running_day"][1] = bad
    heating["running_months"]["2026-03"][0] = bad
    heating["last_running"] = bad
    heating["doubted"] = {_day(1).isoformat(): bad, _day(3).isoformat(): 5.5}
    item["kept"] = {"total": {"2024-01-01": bad, "2024-01-02": 7.0}}
    data["factors"] = {"first": bad, "second": 10.5}

    loaded = Diary.load(data, GAS_COSTS)
    expected = good["devices"]["gw_dev"]
    left = expected["circuits"]["heating"]
    del left["days"][_day(2).isoformat()], left["months"]["2026-01"], left["years"]["2025"]
    del left["running_months"]["2026-03"]
    left |= {"running_day": None, "imported": {"2024-02": 90.0}, "doubted": {_day(3).isoformat(): 5.5}}
    expected["kept"] = {"total": {"2024-01-02": 7.0}}
    good["factors"] = {"second": 10.5}
    assert loaded.dump() == good
    # The next save has nothing of it any more.
    assert Diary.load(_saved(loaded), GAS_COSTS).dump() == good


@pytest.mark.parametrize("damaged", ["x", [5.0], {}])
def test_a_saved_diary_that_is_not_understood_still_is_not_read(damaged: Any) -> None:
    data = _diary([0.5, 4.0]).dump()
    data["devices"]["gw_dev"]["circuits"]["heating"]["days"][_day(1).isoformat()][0] = damaged
    with pytest.raises((TypeError, ValueError)):
        Diary.load(data, GAS_COSTS)


# ------------------------------------------------------------ lists


@pytest.mark.parametrize("bad", NOT_FINITE)
def test_statistics_leave_bad_days_out(bad: float) -> None:
    days = closed_days(consumption(GAS_HEATING, local(TODAY), [0.5, 4.0, bad, 5.5]))
    assert days == [(_day(3), 5.5), (_day(1), 4.0)]


def test_a_list_with_nan_can_stand_still() -> None:
    """NaN is not equal to itself: the list would seem to move on with every poll."""
    check = ArrayCheck()

    def status(day: date) -> str:
        item = consumption(GAS_HEATING, local(day), [0.5, 4.0, float("nan"), 5.5])
        return check.update("gw_dev", {GAS_HEATING: item})[(GAS_HEATING, "day")]

    assert status(TODAY) == status(TODAY) == UNVERIFIED
    assert status(TODAY + timedelta(days=1)) != OK


def test_a_huge_whole_number_can_be_saved() -> None:
    check = ArrayCheck()
    check.update("gw_dev", {GAS_HEATING: consumption(GAS_HEATING, local(TODAY), [0.5, 2**70])})
    assert json_loads(json_bytes(check.dump()))["arrays"][f"gw_dev|{GAS_HEATING}|day"]["values"] == [0.5, 2.0**70]


@pytest.mark.parametrize("bad", [math.inf, math.nan, True, "5"])
def test_a_bad_value_is_no_cooling(bad: Any) -> None:
    """Once a device cooled, its total counts for good."""
    prefix = "heating.power.consumption."
    listed = consumption(f"{prefix}cooling", local(TODAY), [0.0, bad], unit="kilowattHour")
    summary = feature(f"{prefix}summary.cooling", {"currentYear": num(bad, "kilowattHour")})
    for item in (listed, summary):
        assert not ELECTRICITY_COSTS.total_for_good({item["feature"]: item})


# ------------------------------------------------------------ entities


def _specs(platform: str) -> list[Any]:
    """Every entity there can be, with generic ones."""
    generic = feature("heating.new", {
        "number": num(5),
        "percent": num(5, "percent"),
        "bool": {"type": "boolean", "value": True},
        "list": {"type": "array", "value": [1, 2]},
        "text": {"type": "string", "value": "on"},
    })
    cop = [
        feature(f"heating.{kind}.summary.heating", {p: num(4, "kilowattHour") for p in ("lastMonth", "lastYear")})
        for kind in ("heat.production", "power.consumption")
    ]
    seen: dict[str, Any] = {}
    # A COP is only there without gas.
    for dev in (device([*_all_features(), generic]), device(cop)):
        for spec in build_specs(dev, 11.5):
            if spec.platform == platform:
                seen.setdefault(spec.key, (dev, spec))
    return [pytest.param(*found, id=key) for key, found in seen.items()]


def _with(dev: ExtrasDevice, spec: Any, value: Any) -> FakeCoordinator:
    """The device with `value` in every property the entity can read, also inside of lists."""
    features = dict(dev.features)
    now = dt_util.now().isoformat()
    for name in (spec.feature, *spec.inputs):
        features[name] = changed = copy.deepcopy(features[name])
        changed["timestamp"] = now
        for content in changed["properties"].values():
            content["value"] = [value] * 3 if spec.array else value
    if spec.key.startswith("cop_"):
        features = {name: features[name] for name in (spec.feature, *spec.inputs)}
    return FakeCoordinator({dev.identifier: ExtrasDevice(dev.identifier, dev.model, features, datetime.now())})


@pytest.mark.parametrize(("dev", "spec"), _specs("sensor"))
async def test_no_sensor_fails_on_a_bad_value(dev: ExtrasDevice, spec: Any) -> None:
    numeric = spec.unit or spec.device_class or spec.state_class
    for bad in WRONG:
        entity = ViCareExtrasSensor(_with(dev, spec, bad), dev, spec)
        assert isinstance(entity.extra_state_attributes, dict)
        value = entity.native_value
        if spec.value_fn.__name__ == "_count_entries":
            assert value == (len(bad) if isinstance(bad, list) else None)
        elif numeric:
            assert value is None, bad
        else:
            assert value is None or isinstance(value, (str, int))


@pytest.mark.parametrize(("dev", "spec"), _specs("binary_sensor"))
async def test_no_binary_sensor_fails_on_a_bad_value(dev: ExtrasDevice, spec: Any) -> None:
    for bad in WRONG:
        entity = ViCareExtrasBinarySensor(_with(dev, spec, bad), dev, spec)
        assert isinstance(entity.extra_state_attributes, dict)
        assert entity.is_on in (None, True, False)
        if not isinstance(bad, (bool, str)):
            assert entity.is_on is None, bad


@pytest.mark.parametrize("value", [0, -3, -2.5, 1e300])
async def test_finite_numbers_stay_as_they_are(value: float) -> None:
    dev = device([feature("heating.new", {"value": num(value)})])
    [spec] = build_specs(dev)
    assert ViCareExtrasSensor(FakeCoordinator({dev.identifier: dev}), dev, spec).native_value == value


async def test_a_product_too_large_for_a_float_is_unknown() -> None:
    dev = device([feature("heating.gas.consumption.summary.heating", {"currentDay": num(1e308, "cubicMeter")})])
    spec = next(s for s in build_specs(dev, 11.5) if s.key == "gas_energy_heating_currentDay")
    assert ViCareExtrasSensor(FakeCoordinator({dev.identifier: dev}), dev, spec).native_value is None


@pytest.mark.parametrize("day", ["text", 5, [5], ["text"], [{"start": 5}, {"start": "05:00"}]])
async def test_a_bad_schedule_is_unknown(day: Any) -> None:
    days = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    entries = {"type": "Schedule", "value": dict.fromkeys(days, day)}
    dev = device([feature("heating.dhw.schedule", {"active": {"type": "boolean", "value": True}, "entries": entries})])
    spec = next(s for s in build_specs(dev) if s.key == "heating_dhw_schedule_today")
    assert ViCareExtrasSensor(FakeCoordinator({dev.identifier: dev}), dev, spec).native_value is None


# ------------------------------------------------------------ legionella protection, program switch


def _one(name: str, properties: dict[str, Any], **extra: Any) -> tuple[FakeCoordinator, ExtrasDevice]:
    dev = device([feature(name, properties, **extra)])
    return FakeCoordinator({dev.identifier: dev}), dev


@pytest.mark.parametrize("bad", WRONG)
async def test_hygiene_temperature(bad: Any) -> None:
    limits = {"min": bad, "max": bad, "stepping": bad}
    commands = {"setTemperature": {"params": {"targetTemperature": {"constraints": limits}}}}
    entity = HygieneTemperature(*_one(F_TEMP, {"value": num(bad, "celsius")}, commands=commands))
    assert entity.native_value is None
    assert (entity.native_min_value, entity.native_max_value, entity.native_step) == (10, 85, 1)


@pytest.mark.parametrize("commands", [None, [], "text", {"setTemperature": []}, {"setTemperature": {"params": 5}}])
async def test_hygiene_temperature_without_limits(commands: Any) -> None:
    entity = HygieneTemperature(*_one(F_TEMP, {"value": num(60, "celsius")}, commands=commands))
    assert (entity.native_value, entity.native_min_value, entity.native_max_value) == (60, 10, 85)


@pytest.mark.parametrize("bad", [*WRONG, 24, 60, -1])
async def test_hygiene_start(bad: Any) -> None:
    days = {"type": "array", "value": ["Sat"]}
    for hour, minute in ((bad, 0), (24, 0), (3, 60 if bad == 24 else bad)):
        setup = _one(F_TRIGGER, {"startHour": num(hour), "startMinute": num(minute), "weekdays": days})
        assert HygieneStartTime(*setup).native_value is None
    good = _one(F_TRIGGER, {"startHour": num(3), "startMinute": num(30), "weekdays": days})
    assert HygieneStartTime(*good).native_value == time(3, 30)


@pytest.mark.parametrize("bad", [5, True, "text", "", {"a": 5}, [5], [None], [["Sat"]], [{"a": 5}]])
async def test_hygiene_day(bad: Any) -> None:
    """Never "daily": with that a new time would change the plan."""
    setup = _one(F_TRIGGER, {"startHour": num(3), "startMinute": num(0), "weekdays": {"type": "array", "value": bad}})
    entity = HygieneDay(*setup)
    assert entity.current_option is None
    assert len(entity.extra_state_attributes["weekdays"]) == 1


@pytest.mark.parametrize("bad", ["off", "", [], [5], {}, None, math.nan])
async def test_switches(bad: Any) -> None:
    value = {"type": "boolean", "value": bad}
    assert HygieneSwitch(*_one(F_HYGIENE, {"enabled": value})).is_on is None
    name = "heating.circuits.0.operating.programs.forcedLastFromSchedule"
    assert HoldScheduleProgramSwitch(*_one(name, {"active": value}), "0").is_on is None
