"""Electricity history and COP for heat pumps (issue #28, Vitocal 250-A data)."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

from custom_components.vicare_extras.descriptions import build_specs
from custom_components.vicare_extras.entity import ViCareExtrasEntity

from .common import device, feature, num

TS = "2026-12-04T11:10:21.327Z"
READ_AT = "2026-12-03T11:54:12.457Z"


def _arr(values: list[float]) -> dict:
    return {"type": "array", "value": values, "unit": "kilowattHour"}


def _power(circuit: str = "heating", ts: str = TS) -> dict:
    return feature(
        f"heating.power.consumption.{circuit}",
        {
            "day": _arr([0.4, 8.4, 10.5, 13.8, 10.5, 13.2, 18.6, 18.6]),
            "week": _arr([43.6, 117.3, 67.3, 80.5, 56.7]),
            "month": _arr([33.1, 332.3] + [0] * 11),
            "year": _arr([369.1, 0]),
            "dayValueReadAt": {"type": "string", "value": READ_AT},
        },
        timestamp=ts,
    )


def _summary(name: str, last_month: float, last_year: float = 0, ts: str = TS) -> dict:
    return feature(
        name,
        {
            "currentDay": num(1, "kilowattHour"),
            "lastMonth": num(last_month, "kilowattHour"),
            "lastYear": num(last_year, "kilowattHour"),
        },
        timestamp=ts,
    )


def _specs(*features: dict) -> dict:
    return {s.key: s for s in build_specs(device(list(features)))}


def _on(day: str):
    """Pretend today is `day` (dates are only shown for a timestamp from today)."""
    return patch("custom_components.vicare_extras.descriptions._today", return_value=date.fromisoformat(day))


async def test_previous_periods_from_arrays() -> None:
    feat = _power()
    specs = _specs(feat)
    day = specs["power_consumption_heating_previous_day"]
    with _on("2026-12-04"):
        assert day.value_fn(feat) == 8.4
    assert day.unit == "kWh" and day.device_class == "energy" and day.state_class is None
    assert day.translation_key == "power_consumption_heating_previous_day"
    with _on("2026-12-04"):
        attrs = day.attrs_fn(feat)
    assert attrs["period"] == "2026-12-03"
    # index 0 (running day) is left out of the history
    assert list(attrs["history"].items())[:2] == [("2026-12-03", 8.4), ("2026-12-02", 10.5)]
    assert "2026-12-04" not in attrs["history"]
    assert attrs["value_read_at"] == READ_AT
    month = specs["power_consumption_heating_previous_month"]
    with _on("2026-12-04"):
        assert month.value_fn(feat) == 332.3
    with _on("2026-12-04"):
        assert specs["power_consumption_heating_previous_week"].attrs_fn(feat)["period"] == "2026-W48"
        assert month.attrs_fn(feat)["period"] == "2026-11"
        assert specs["power_consumption_heating_previous_year"].attrs_fn(feat)["period"] == "2025"


async def test_month_rolls_over_the_year() -> None:
    feat = _power(ts="2027-01-01T10:00:00Z")
    spec = _specs(feat)["power_consumption_heating_previous_month"]
    with _on("2027-01-01"):
        assert spec.attrs_fn(feat)["period"] == "2026-12"


async def test_week_and_year_disabled_by_default() -> None:
    specs = _specs(_power("total"))
    assert specs["power_consumption_total_previous_day"].enabled_default
    assert specs["power_consumption_total_previous_month"].enabled_default
    assert not specs["power_consumption_total_previous_week"].enabled_default
    assert not specs["power_consumption_total_previous_year"].enabled_default


async def test_short_array_is_unknown() -> None:
    feat = feature("heating.power.consumption.dhw", {"year": _arr([121.3])}, timestamp=TS)
    assert _specs(feat)["power_consumption_dhw_previous_year"].value_fn(feat) is None


async def test_cop_from_closed_summaries() -> None:
    heat = _summary("heating.heat.production.summary.heating", 1563.8)
    power = _summary("heating.power.consumption.summary.heating", 332.3)
    specs = _specs(heat, power)
    cop = specs["cop_heating_last_month"]
    assert cop.inputs == ("heating.power.consumption.summary.heating",)
    assert cop.value_fn(heat, power) == 4.71
    assert cop.attrs_fn(heat, power) == {"heat_kwh": 1563.8, "electricity_kwh": 332.3}
    # no consumption last year: unknown, not a division by zero
    assert specs["cop_heating_last_year"].value_fn(heat, power) is None


async def test_heat_pump_heat_production_has_no_gas_note() -> None:
    heat = _summary("heating.heat.production.summary.heating", 1563.8)
    spec = _specs(heat, _power())["heat_production_heating_currentDay"]
    assert spec.attrs_fn is None


async def test_gas_boiler_gets_electricity_but_no_cop() -> None:
    """A Vitodens 200 reports auxiliary power and heat too (gas x 10)."""
    gas = feature("heating.gas.consumption.summary.heating", {"currentDay": num(1, "cubicMeter")})
    heat = _summary("heating.heat.production.summary.heating", 620.4)
    power = _summary("heating.power.consumption.summary.heating", 8.8)
    keys = set(_specs(gas, heat, power, _power()))
    assert "power_consumption_heating_previous_day" in keys
    assert not any(k.startswith("cop_") for k in keys)


async def test_sensor_exists_while_the_array_is_still_empty() -> None:
    feat = feature(
        "heating.power.consumption.heating", {"day": {"type": "array", "value": None}}, timestamp=TS
    )
    spec = _specs(feat)["power_consumption_heating_previous_day"]
    assert spec.value_fn(feat) is None
    with _on("2026-12-04"):
        assert spec.attrs_fn(feat) == {"period": "2026-12-03"}


async def test_no_arrays_no_entities() -> None:
    feat = feature("heating.power.consumption.heating", {}, timestamp=TS)
    assert not any(k.startswith("power_consumption_") for k in _specs(feat))


async def test_missing_timestamp_withholds_value_and_dates() -> None:
    feat = _power()
    del feat["timestamp"]
    spec = _specs(feat)["power_consumption_heating_previous_day"]
    assert spec.value_fn(feat) is None
    assert spec.attrs_fn(feat) == {"value_read_at": READ_AT}


async def test_cop_unknown_while_summaries_straddle_a_month_change() -> None:
    heat = _summary("heating.heat.production.summary.heating", 1563.8, 9000, ts="2026-12-01T10:00:00Z")
    power = _summary("heating.power.consumption.summary.heating", 300.0, 2000, ts="2026-11-30T21:00:00Z")
    specs = _specs(heat, power)
    assert specs["cop_heating_last_month"].value_fn(heat, power) is None
    # Review on PR #29: no mixed-period inputs in the attributes either.
    assert specs["cop_heating_last_month"].attrs_fn(heat, power) == {}
    # same year: the yearly COP is fine
    assert specs["cop_heating_last_year"].value_fn(heat, power) == 4.5
    no_ts = dict(power)
    del no_ts["timestamp"]
    assert specs["cop_heating_last_month"].value_fn(heat, no_ts) is None


async def test_cop_ignores_non_numeric_values() -> None:
    heat = _summary("heating.heat.production.summary.heating", 1563.8)
    power = feature(
        "heating.power.consumption.summary.heating",
        {"lastMonth": {"type": "string", "value": "n/a"}},
        timestamp=TS,
    )
    assert _specs(heat, power)["cop_heating_last_month"].value_fn(heat, power) is None


async def test_disabled_gas_feature_does_not_hide_cop() -> None:
    gas = feature("heating.gas.consumption.summary.heating", {}, isEnabled=False)
    heat = _summary("heating.heat.production.summary.heating", 1563.8)
    power = _summary("heating.power.consumption.summary.heating", 332.3)
    assert "cop_heating_last_month" in _specs(gas, heat, power)


async def test_cop_unknown_once_gas_data_appears_after_setup() -> None:
    # Review on PR #30: specs are built once, so a COP entity created before
    # gas consumption showed up must not divide heat by auxiliary power.
    heat = _summary("heating.heat.production.summary.heating", 620.4)
    power = _summary("heating.power.consumption.summary.heating", 8.8)
    dev = device([heat, power])
    spec = {s.key: s for s in build_specs(dev)}["cop_heating_last_month"]
    coordinator = MagicMock(data={dev.identifier: dev})
    entity = ViCareExtrasEntity(coordinator, dev, spec)
    assert entity._raw_value() == 70.5
    gas = feature("heating.gas.consumption.summary.heating", {"lastMonth": num(60, "cubicMeter")})
    coordinator.data = {dev.identifier: device([heat, power, gas])}
    assert entity._raw_value() is None


async def test_week_label_across_the_year_boundary() -> None:
    feat = _power(ts="2027-01-06T10:00:00Z")  # Wednesday of 2027-W01
    with _on("2027-01-06"):
        attrs = _specs(feat)["power_consumption_heating_previous_week"].attrs_fn(feat)
    assert attrs["period"] == "2026-W53"
    assert list(attrs["history"])[:2] == ["2026-W53", "2026-W52"]


async def test_history_skips_non_numeric_entries() -> None:
    feat = feature(
        "heating.power.consumption.dhw",
        {"day": _arr([1.0, 2.0, None, 3.0])},
        timestamp=TS,
    )
    spec = _specs(feat)["power_consumption_dhw_previous_day"]
    with _on("2026-12-04"):
        assert spec.attrs_fn(feat)["history"] == {"2026-12-03": 2.0, "2026-12-01": 3.0}
    bad = feature("heating.power.consumption.dhw", {"day": _arr([1.0, "x"])}, timestamp=TS)
    assert spec.value_fn(bad) is None


async def test_value_and_dates_withheld_while_the_timestamp_is_not_from_today() -> None:
    """The array may already have moved on while the timestamp names yesterday.

    Review on PR #29: not only the dates, the value is just as uncertain then.
    """
    feat = _power()  # timestamp 2026-12-04
    specs = _specs(feat)
    spec = specs["power_consumption_heating_previous_day"]
    with _on("2026-12-05"):
        assert spec.attrs_fn(feat) == {"value_read_at": READ_AT}
        assert spec.value_fn(feat) is None
        # same month: the previous month is still certain
        assert specs["power_consumption_heating_previous_month"].value_fn(feat) == 332.3
    with _on("2027-01-01"):
        assert specs["power_consumption_heating_previous_month"].value_fn(feat) is None


async def test_frozen_or_inconsistent_array_is_unknown() -> None:
    """Issue #28: the coordinator's array check hides the value and its dates."""
    feat = _power("total", ts="2026-12-08T09:00:00Z")
    dev = device([feat])
    spec = {s.key: s for s in build_specs(dev)}["power_consumption_total_previous_day"]
    assert spec.array == "day"
    coordinator = MagicMock(data={dev.identifier: dev})
    entity = ViCareExtrasEntity(coordinator, dev, spec)
    with _on("2026-12-08"):
        assert entity._raw_value() == 8.4
        assert "history" in entity.extra_state_attributes
        for status in ("frozen", "inconsistent"):
            dev.array_status = {("heating.power.consumption.total", "day"): status}
            assert entity._raw_value() is None
            assert entity.extra_state_attributes == {
                "feature": "heating.power.consumption.total",
                "array_check": status,
            }
        # Not yet seen moving is no reason to hide it; other arrays do not matter.
        dev.array_status = {
            ("heating.power.consumption.total", "day"): "unverified",
            ("heating.power.consumption.total", "month"): "frozen",
        }
        assert entity._raw_value() == 8.4
        assert "array_check" not in entity.extra_state_attributes
