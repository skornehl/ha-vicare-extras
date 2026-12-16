"""What the gas diary takes from a poll. All numbers are invented."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from typing import Any

import pytest

from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.coordinator import ExtrasDevice
from custom_components.vicare_extras.cost_kinds import GAS_COSTS
from custom_components.vicare_extras.costs import CORE_LIST, LIST, RUNNING, Measured
from custom_components.vicare_extras.diary import Circuit, Device, Diary
from custom_components.vicare_extras.power_check import FROZEN, INCONSISTENT, OK, UNVERIFIED

from .common import feature, num
from .gas_dumps import DUMPS, UNITS, dump

TODAY = date(2026, 3, 10)
YESTERDAY = date(2026, 3, 9)
NAME = "heating.gas.consumption.heating"


def _at(day: date, hour: int = 12) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=dt_util.get_default_time_zone())


def _feature(values: dict[str, list[float | None]], now: datetime, unit: str = "cubicMeter") -> dict[str, Any]:
    return feature(
        NAME,
        {p: {"type": "array", "value": v, "unit": unit} for p, v in values.items()},
        timestamp=now.isoformat(),
    )


def _summary(value: float, now: datetime, circuit: str = "heating") -> dict[str, Any]:
    return feature(
        f"heating.gas.consumption.summary.{circuit}",
        {"currentDay": num(value, "cubicMeter")},
        timestamp=now.isoformat(),
    )


def _device(features: list[dict[str, Any]], fetched: datetime, **status: str) -> ExtrasDevice:
    snapshot = ExtrasDevice("gw_dev", "E3 Vitodens 200", {f["feature"]: f for f in features}, fetched)
    snapshot.array_status = {(NAME, period): value for period, value in status.items()}
    return snapshot


LISTS = {"day": [0.5, 4.0, None, 5.5], "month": [40.0, 130.0, 150.0], "year": [320.0, 1200.0]}


def _heating(diary: Diary) -> Circuit:
    return diary.devices["gw_dev"].circuits["heating"]


def test_lists() -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    assert diary.read(_device([_feature(LISTS, now)], now, day=OK, month=UNVERIFIED, year=OK), TODAY)
    heating = _heating(diary)
    assert heating.days == {YESTERDAY: Measured(4.0, LIST), date(2026, 3, 7): Measured(5.5, LIST)}
    assert heating.months == {"2026-02": 130.0, "2026-01": 150.0}
    assert heating.years == {"2025": 1200.0}
    assert heating.running_day == (TODAY, 0.5)
    assert heating.running_months == {"2026-03": (40.0, TODAY)}
    assert heating.measured(TODAY)[TODAY] == Measured(0.5, RUNNING)
    assert TODAY not in heating.measured(TODAY + timedelta(days=1))
    # The same again changes nothing.
    assert not diary.read(_device([_feature(LISTS, now)], now, day=OK, month=OK, year=OK), TODAY)


@pytest.mark.parametrize("status", [FROZEN, INCONSISTENT, UNVERIFIED, None])
def test_day_list_has_to_be_seen_moving(status) -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature(LISTS, now), _summary(0.7, now)], now, **({"day": status} if status else {})), TODAY)
    assert _heating(diary).days == {}
    # Today then comes from the summary.
    assert _heating(diary).running_day == (TODAY, 0.7)


@pytest.mark.parametrize("status", [FROZEN, INCONSISTENT])
def test_months_and_years_of_an_untrusted_list_are_left_out(status) -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature(LISTS, now)], now, month=status, year=status), TODAY)
    assert (_heating(diary).months, _heating(diary).years) == ({}, {})


def test_old_data_is_not_taken() -> None:
    diary = Diary(GAS_COSTS)
    before = _at(YESTERDAY, 22)
    # Fetched today, but the list is from yesterday; and the other way round.
    diary.read(_device([_feature(LISTS, before), _summary(3.0, before)], _at(TODAY), day=OK, month=OK), TODAY)
    assert _heating(diary).days == {} and _heating(diary).running_day is None
    assert not diary.read(_device([_feature(LISTS, _at(TODAY))], before, day=OK), TODAY)
    assert not diary.read(_device([], _at(TODAY)), TODAY)  # no current data
    assert _heating(diary).days == {}


def test_midnight_carries_the_day_over() -> None:
    diary = Diary(GAS_COSTS)
    evening = _at(YESTERDAY, 23)
    diary.read(_device([_summary(6.5, evening)], evening), YESTERDAY)
    assert not diary.close_days(YESTERDAY)
    assert diary.close_days(TODAY)
    heating = _heating(diary)
    assert heating.days == {YESTERDAY: Measured(6.5, RUNNING, complete=False)}
    # The summary still shows yesterday's gas, with a new timestamp.
    midnight = _at(TODAY, 0)
    diary.read(_device([_summary(6.5, midnight)], midnight), TODAY)
    assert heating.running_day is None
    # Also once the recorder had a more exact value for yesterday.
    heating.set_day(YESTERDAY, Measured(6.4, CORE_LIST))
    diary.read(_device([_summary(6.5, midnight)], midnight), TODAY)
    assert heating.running_day is None
    diary.read(_device([_summary(0.1, midnight)], midnight), TODAY)
    assert heating.running_day == (TODAY, 0.1)
    diary.read(_device([_summary(6.5, _at(TODAY, 20))], _at(TODAY, 20)), TODAY)
    assert heating.running_day == (TODAY, 6.5)  # really burned as much again
    # The list replaces the carried value, a lower core value does not come back.
    diary.read(_device([_feature({"day": [6.6, 7.0]}, _at(TODAY, 21))], _at(TODAY, 21), day=OK), TODAY)
    assert heating.days[YESTERDAY] == Measured(7.0, LIST)
    assert not heating.set_day(YESTERDAY, Measured(6.9, CORE_LIST))


def test_an_emptied_list_wipes_nothing() -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature(LISTS, now)], now, month=OK, year=OK), TODAY)
    reset = {"month": [0.0, 131.0, 0.0], "year": [0.0, 0.0]}
    assert diary.read(_device([_feature(reset, now)], now, month=OK, year=OK), TODAY)
    assert _heating(diary).months == {"2026-02": 131.0, "2026-01": 150.0}  # only the correction
    assert _heating(diary).years == {"2025": 1200.0}


def test_reset_lists_leave_the_days_alone() -> None:
    """Nothing but zeros from some point on; a 0 between other values is a correction."""
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature({"day": [1.0, 4.0, 3.0, 2.0, 5.0]}, now)], now, day=OK), TODAY)
    before = dict(_heating(diary).days)
    diary.read(_device([_feature({"day": [0.0] * 5}, now)], now, day=OK), TODAY)
    assert _heating(diary).days == before
    diary.read(_device([_feature({"day": [1.0, 4.0, 0.0, 2.0, 5.0]}, now)], now, day=OK), TODAY)
    assert _heating(diary).days[date(2026, 3, 8)] == Measured(0.0, LIST)


# Newest first, on 28 February: the running day and month, then the closed ones.
BEFORE = {"day": [4.8, 4.0, 5.0, 6.0, 5.5], "month": [130.0, 150.0, 110.0, 0.0, 0.0, 30.0], "year": [280.0, 1200.0, 1100.0]}


@pytest.mark.parametrize("last", [4.8, 4.9])
def test_lists_of_the_day_before_with_a_new_timestamp(last) -> None:
    """Shortly after midnight on the 1st the lists have not moved on; the last gas may be in them."""
    diary = Diary(GAS_COSTS)
    evening, night = _at(date(2026, 2, 28), 23), _at(date(2026, 3, 1), 0)
    status = dict.fromkeys(("day", "month", "year"), OK)
    diary.read(_device([_feature(BEFORE, evening)], evening, **status), date(2026, 2, 28))
    before = json.dumps(_heating(diary).dump()["days"]), dict(_heating(diary).months), dict(_heating(diary).years)
    today = date(2026, 3, 1)
    diary.close_days(today)
    late = {"day": [last, *BEFORE["day"][1:]], "month": [125.2 + last, *BEFORE["month"][1:]], "year": BEFORE["year"]}
    diary.read(_device([_feature(late, night)], night, **status), today)
    heating = _heating(diary)
    assert (heating.months, heating.years) == (before[1], before[2])
    assert heating.days[date(2026, 2, 27)] == Measured(4.0, LIST)
    assert heating.running_day is None
    assert heating.running_months == {"2026-02": (130.0, date(2026, 2, 28))}
    # Then they move on.
    moved = {
        "day": [0.1, 4.9, *BEFORE["day"][1:-1]],
        "month": [0.1, 130.1, *BEFORE["month"][1:-1]],
        "year": [280.1, 1200.0, 1100.0],
    }
    diary.read(_device([_feature(moved, night)], night, **status), today)
    assert heating.days[date(2026, 2, 28)] == Measured(4.9, LIST)
    assert heating.months == {
        "2026-02": 130.1, "2026-01": 150.0, "2025-12": 110.0, "2025-11": 0.0, "2025-10": 0.0, "2025-09": 30.0
    }
    assert heating.running_months == {"2026-03": (0.1, today)}


def test_first_poll_before_the_lists_moved_on_is_put_right() -> None:
    """There is nothing to compare with yet; the next list corrects all of it, also the zeros."""
    diary = Diary(GAS_COSTS)
    night = _at(date(2026, 3, 1), 0)
    today = date(2026, 3, 1)
    diary.read(_device([_feature(BEFORE, night)], night, month=UNVERIFIED), today)
    assert _heating(diary).months["2026-02"] == 150.0  # January's
    assert _heating(diary).months["2025-10"] == 30.0  # September's
    moved = {"month": [0.1, 130.0, *BEFORE["month"][1:]]}
    diary.read(_device([_feature(moved, night)], night, month=OK), today)
    assert _heating(diary).months == {
        "2026-02": 130.0, "2026-01": 150.0, "2025-12": 110.0, "2025-11": 0.0, "2025-10": 0.0, "2025-09": 30.0
    }


def test_month_without_a_closed_value_keeps_its_last_one() -> None:
    diary = Diary(GAS_COSTS)
    february, march = _at(date(2026, 2, 28)), _at(date(2026, 3, 1))
    diary.read(_device([_feature({"month": [130.0, 150.0]}, february)], february, month=OK), date(2026, 2, 28))
    diary.read(_device([_feature({"month": [0.5, None, 150.0]}, march)], march, month=OK), date(2026, 3, 1))
    assert _heating(diary).running_months == {
        "2026-02": (130.0, date(2026, 2, 28)), "2026-03": (0.5, date(2026, 3, 1))
    }
    diary.read(_device([_feature({"month": [0.6, 131.0, 150.0]}, march)], march, month=OK), date(2026, 3, 1))
    assert _heating(diary).running_months == {"2026-03": (0.6, date(2026, 3, 1))}


def test_changed_unit_is_not_mixed(caplog) -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature(LISTS, now)], now, day=OK), TODAY)
    before = json.dumps(diary.dump())
    other = _device([_feature({"day": [5.0, 44.0]}, now, "kilowattHour")], now, day=OK)
    for _ in range(2):
        assert not diary.read(other, TODAY)
    assert json.dumps(diary.dump()) == before
    assert caplog.text.count("now reports kWh") == 1


def test_circuit_with_nothing_but_years_counts() -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    assert not Circuit()
    diary.read(_device([_feature({"year": [320.0, 1200.0]}, now)], now, year=OK), TODAY)
    assert _heating(diary).years == {"2025": 1200.0}
    assert _heating(diary)


def test_saved_and_loaded() -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature(LISTS, now)], now, day=OK, month=OK, year=OK), TODAY)
    device = diary.devices["gw_dev"]
    device.recorder_read = TODAY
    device.kept = {"total": {date(2024, 5, 1): 1.25}}
    _heating(diary).rejected = {date(2025, 4, 5): "backwards"}
    saved = json.loads(json.dumps(diary.dump()))
    assert Diary.load(saved, GAS_COSTS).devices == diary.devices
    empty = Diary(GAS_COSTS)
    empty.read(_device([_summary(0.0, _at(YESTERDAY))], _at(TODAY)), TODAY)
    assert Diary.load(json.loads(json.dumps(empty.dump())), GAS_COSTS).devices == empty.devices


def test_entered_months_are_kept_apart() -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature(LISTS, now)], now, day=OK, month=OK), TODAY)
    device = diary.devices["gw_dev"]
    for label, value in (("2021-08", 10.0), ("2021-09", 11.0), ("2021-10", 12.0), ("2021-08", 10.5)):
        device.import_month("heating", label, value)
    device.import_month("dhw", "2021-09", 3.0)
    assert _heating(diary).imported == {"2021-08": 10.5, "2021-09": 11.0, "2021-10": 12.0}
    assert "2021-08" not in _heating(diary).months
    assert Diary.load(json.loads(json.dumps(diary.dump())), GAS_COSTS).devices == diary.devices
    assert device.remove_months("2021-09", "2021-09") == {"2021-09": {"heating": 11.0, "dhw": 3.0}}
    assert _heating(diary).imported == {"2021-08": 10.5, "2021-10": 12.0}
    assert device.removed == {"heating": {"2021-09"}, "dhw": {"2021-09"}}
    assert Diary.load(json.loads(json.dumps(diary.dump())), GAS_COSTS).devices == diary.devices
    # Entered again: its days may not disappear any more.
    device.import_month("heating", "2021-09", 11.0)
    assert device.removed["heating"] == set()
    assert list(device.remove_months(None, None)) == ["2021-08", "2021-09", "2021-10"]
    assert _heating(diary).months  # measured values stay


@pytest.mark.parametrize("saved", [True, False])
@pytest.mark.parametrize(
    ("circuits", "left"), [((), {"heating", "dhw", "total"}), (("heating",), {"dhw"}), (("heating", "dhw"), set())]
)
def test_month_it_was_connected_is_replaced_by_circuit(circuits, left, saved) -> None:
    """September has only the gas since then, August none at all. October is a whole month."""
    device = Device("Boiler", "m³")
    for name, value in (("heating", 60.0), ("dhw", 20.0), ("total", 80.0)):
        device.circuit(name).months = {"2025-08": 0.0, "2025-09": value, "2025-10": value}
    if saved:
        for name in circuits:
            device.import_month(name, "2025-09", 90.0)
            device.import_month(name, "2025-08", 90.0)
    labels = () if saved or not circuits else ("2025-08", "2025-09")
    entering = {label: dict.fromkeys(circuits, 90.0) for label in labels}
    months = device.closed_months(entering)
    assert {name for name in months if "2025-09" in months[name]} == left
    assert {name for name in months if "2025-08" in months[name]} == (set() if circuits else set(months))
    assert all("2025-10" in values for values in months.values())


def test_diary_without_entered_months_still_loads() -> None:
    """As saved before they existed."""
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature(LISTS, now)], now, day=OK), TODAY)
    saved = json.loads(json.dumps(diary.dump()))
    del saved["devices"]["gw_dev"]["removed"], saved["devices"]["gw_dev"]["circuits"]["heating"]["imported"]
    assert Diary.load(saved, GAS_COSTS).devices == diary.devices


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("unit",), "ft³"),
        (("recorder_read",), "yesterday"),
        (("circuits", "heating", "days", "2026-03-09"), [4.0, "unknown source", True]),
        (("circuits", "heating", "days", "2026-03-09"), 4.0),
        (("circuits", "heating", "months"), None),
        (("kept",), [1]),
    ],
)
def test_nothing_is_skipped_silently_when_loading(path, value) -> None:
    diary = Diary(GAS_COSTS)
    now = _at(TODAY)
    diary.read(_device([_feature(LISTS, now)], now, day=OK), TODAY)
    saved = json.loads(json.dumps(diary.dump()))
    place = saved["devices"]["gw_dev"]
    for key in path[:-1]:
        place = place[key]
    place[path[-1]] = value
    with pytest.raises((KeyError, TypeError, ValueError, AttributeError)):
        Diary.load(saved, GAS_COSTS)


@pytest.mark.parametrize("name", DUMPS)
def test_unit_and_circuits_of_real_devices(name) -> None:
    features = dump(name)
    assert GAS_COSTS.unit(features) == UNITS[name]
    diary = Diary(GAS_COSTS)
    stamp = next(f["timestamp"] for f in features.values() if f.get("timestamp"))
    fetched = dt_util.parse_datetime(stamp)
    today = dt_util.as_local(fetched).date()
    diary.read(ExtrasDevice("gw_dev", name, features, fetched), today)
    device = diary.devices["gw_dev"]
    # Only a fuel cell burns gas that is neither heating nor hot water.
    assert device.uses_total is name.startswith("Vitovalor")


def test_device_without_gas() -> None:
    assert GAS_COSTS.unit({}) is None
    assert GAS_COSTS.unit({NAME: {**_feature(LISTS, _at(TODAY)), "isEnabled": False}}) is None
    assert GAS_COSTS.unit({NAME: _feature(LISTS, _at(TODAY), "unknownUnit")}) is None
