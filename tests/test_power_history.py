"""Electricity history and COP for heat pumps (issue #28, Vitocal 250-A data)."""

from __future__ import annotations

from custom_components.vicare_extras.descriptions import build_specs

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


def _summary(name: str, last_month: float, last_year: float = 0) -> dict:
    return feature(
        name,
        {
            "currentDay": num(1, "kilowattHour"),
            "lastMonth": num(last_month, "kilowattHour"),
            "lastYear": num(last_year, "kilowattHour"),
        },
    )


def _specs(*features: dict) -> dict:
    return {s.key: s for s in build_specs(device(list(features)))}


async def test_previous_periods_from_arrays() -> None:
    feat = _power()
    specs = _specs(feat)
    day = specs["power_consumption_heating_previous_day"]
    assert day.value_fn(feat) == 8.4
    assert day.unit == "kWh" and day.device_class == "energy" and day.state_class is None
    assert day.translation_key == "power_consumption_heating_previous_day"
    attrs = day.attrs_fn(feat)
    assert attrs["period"] == "2026-12-03"
    # index 0 (running day) is left out of the history
    assert list(attrs["history"].items())[:2] == [("2026-12-03", 8.4), ("2026-12-02", 10.5)]
    assert "2026-12-04" not in attrs["history"]
    assert attrs["value_read_at"] == READ_AT
    assert specs["power_consumption_heating_previous_week"].attrs_fn(feat)["period"] == "2026-W48"
    month = specs["power_consumption_heating_previous_month"]
    assert month.value_fn(feat) == 332.3
    assert month.attrs_fn(feat)["period"] == "2026-11"
    assert specs["power_consumption_heating_previous_year"].attrs_fn(feat)["period"] == "2025"


async def test_month_rolls_over_the_year() -> None:
    feat = _power(ts="2027-01-01T10:00:00Z")
    spec = _specs(feat)["power_consumption_heating_previous_month"]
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
    cop = specs["cop_heating_lastMonth"]
    assert cop.inputs == ("heating.power.consumption.summary.heating",)
    assert cop.value_fn(heat, power) == 4.71
    assert cop.attrs_fn(heat, power) == {"heat_kwh": 1563.8, "electricity_kwh": 332.3}
    # no consumption last year: unknown, not a division by zero
    assert specs["cop_heating_lastYear"].value_fn(heat, power) is None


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


async def test_no_arrays_no_entities() -> None:
    feat = feature("heating.power.consumption.heating", {}, timestamp=TS)
    assert not any(k.startswith("power_consumption_") for k in _specs(feat))


async def test_missing_timestamp_keeps_value_without_dates() -> None:
    feat = _power()
    del feat["timestamp"]
    spec = _specs(feat)["power_consumption_heating_previous_day"]
    assert spec.value_fn(feat) == 8.4
    assert spec.attrs_fn(feat) == {"value_read_at": READ_AT}
