"""Data points added from the Viessmann data point list (2026-12)."""

from __future__ import annotations

import asyncio

import pytest

from homeassistant.exceptions import ServiceValidationError

from custom_components.vicare_extras.descriptions import build_specs
from custom_components.vicare_extras.programs import (
    HoldScheduleProgramSwitch,
    forced_program_circuits,
    program_switch_keys,
    program_switches,
)

from .common import FakeCoordinator, FakeHass, core_device, device, feature, num

ACTIVE = {"active": {"type": "boolean", "value": True}}
EPOCH = "1970-01-01T00:00:00.000Z"


def _stats(name: str, counts: dict[str, int], last: dict[str, str] | None = None) -> dict:
    props = {}
    for word, count in counts.items():
        props[f"count{word}"] = num(count)
        props[f"timestamp{word}"] = {"type": "string", "value": (last or {}).get(word, EPOCH)}
    return feature(name, props)


PRESSURE_TOTAL = feature(
    "heating.configuration.pressure.total",
    {
        "defaultPressure": num(1.5, "bar"),
        "normalPressureDelta": num(0.5, "bar"),
        "maximumPressure": num(2.7, "bar"),
        "errorThreshold": num(3.5, "bar"),
    },
)


def _features() -> list[dict]:
    """Shapes as in PyViCare's fixtures (Vitodens 200-W, Vitocal 200-A/222-S/200-S, Vitodens 100-W)."""
    energy_saving = {**ACTIVE, "demand": {"type": "string", "value": "heating"},
                     "reason": {"type": "string", "value": "summerEco"}}
    return [
        _stats("device.timeseries.ignitionTimeSteps", {"One": 0, "Four": 14, "Five": 31},
               {"Four": "2026-11-30T05:01:00.000Z", "Five": "2026-12-01T06:00:00.000Z"}),
        _stats("device.timeseries.monitoringIonization", {"One": 0, "Four": 3}),
        _stats("device.timeseries.water.pressure.peaks", {"One": 0, "Two": 0, "Three": 0, "Four": 0}),
        PRESSURE_TOTAL,
        feature("heating.sensors.pressure.supply", {"value": num(1.6, "bar")}),
        feature("heating.boiler.temperature.current", {"value": num(59, "celsius")}),
        feature("heating.calculated.temperature.outside", {"value": num(10, "celsius")}),
        feature("heating.sensors.temperature.allengra",
                {"status": {"type": "string", "value": "connected"}, "value": num(25.7, "celsius")}),
        feature("heating.configuration.temperature.outside.DampingFactor", {"value": num(10, "minute")}),
        feature("heating.burners.0.demand.temperature", {"value": num(37.9, "celsius")}),
        feature("heating.circuits.0.configuration.summerEco.absolute",
                {**ACTIVE, "threshold": num(23, "celsius")}),
        feature("heating.circuits.0.temperature.levels", {"min": num(25, "celsius"), "max": num(60, "celsius")}),
        *(feature(f"heating.circuits.0.operating.programs.{p}", energy_saving)
          for p in ("normalEnergySaving", "comfortEnergySaving", "reducedCoolingEnergySaving",
                    "normalCoolingEnergySaving", "comfortCoolingEnergySaving")),
        feature("heating.dhw.temperature.hysteresis", {"value": num(5)}),
        feature("heating.dhw.temperature.levels",
                {"min": num(10, "celsius"), "max": num(60, "celsius"), "default": num(50, "celsius")}),
        feature("heating.dhw.scaldProtection", ACTIVE),
        feature("heating.configuration.bufferCylinderSize", {"value": num(300, "liter")}),
        feature("heating.configuration.centralHeatingCylinderSize", {"value": num(0, "liter")}),
        feature("heating.configuration.dhwCylinderSize", {"value": num(0, "liter")}),
        feature("heating.configuration.houseHeatingLoad", {"value": num(0, "kilowattHour/year")}),
        feature("heating.configuration.houseOrientation",
                {"horizontal": num(0, "degree"), "vertical": num(0, "degree")}),
        feature("heating.configuration.gasType", {"value": {"type": "string", "value": "EGas"}}),
        feature("heating.configuration.internalPumps",
                {"defaultLimit": num(95, "percent"), "maximumLimit": num(95, "percent"),
                 "minimumLimit": num(20, "percent")}),
        feature("heating.configuration.dhwCylinderPump",
                {"defaultLimit": num(65, "percent"), "maximumLimit": num(100, "percent"),
                 "minimumLimit": num(60, "percent")}),
    ]


def _specs(features: list[dict] | None = None) -> dict:
    return {s.key: s for s in build_specs(device(_features() if features is None else features))}


def _value(spec, features: list[dict] | None = None):
    feats = {f["feature"]: f for f in (_features() if features is None else features)}
    return spec.value_fn(feats[spec.feature], *(feats[n] for n in spec.inputs))


async def test_every_new_data_point_gets_a_curated_entity_and_no_generic_one() -> None:
    specs = _specs()
    expected = {
        "ignition_time_statistics", "ionization_monitoring_statistics", "water_pressure_peaks",
        "system_pressure_outside_normal_range", "primary_circuit_target_temperature",
        "calculated_outside_temperature", "allengra_return_temperature", "outside_temperature_damping",
        "burner_0_demand_temperature", "circuit_0_summer_eco_function", "circuit_0_summer_eco_threshold",
        "circuit_0_supply_temperature_min", "circuit_0_supply_temperature_max",
        "circuit_0_program_normalEnergySaving", "circuit_0_program_comfortEnergySaving",
        "circuit_0_program_reducedCoolingEnergySaving", "circuit_0_program_normalCoolingEnergySaving",
        "circuit_0_program_comfortCoolingEnergySaving", "dhw_hysteresis", "dhw_temperature_min",
        "dhw_temperature_max", "dhw_temperature_default", "dhw_scald_protection", "buffer_cylinder_size",
        "central_heating_cylinder_size", "dhw_cylinder_size", "house_heating_load",
        "house_orientation_horizontal", "house_orientation_vertical", "gas_type",
        "internal_pump_default_limit", "dhw_cylinder_pump_default_limit",
    }
    assert expected <= set(specs), expected - set(specs)
    # The supply pressure is a core sensor; everything else is curated now.
    assert not [s.key for s in specs.values() if s.key.startswith("x_")]


async def test_units_and_categories() -> None:
    specs = _specs()
    assert specs["buffer_cylinder_size"].unit == "L"
    assert specs["buffer_cylinder_size"].device_class == "volume_storage"
    assert specs["buffer_cylinder_size"].diagnostic
    assert specs["outside_temperature_damping"].unit == "min"
    assert specs["outside_temperature_damping"].device_class == "duration"
    assert specs["primary_circuit_target_temperature"].unit == "°C"
    assert not specs["primary_circuit_target_temperature"].diagnostic
    assert specs["dhw_hysteresis"].unit == "K"
    assert _value(specs["gas_type"]) == "EGas"
    assert _value(specs["house_orientation_vertical"]) == 0
    assert _value(specs["internal_pump_default_limit"]) == 95
    feats = {f["feature"]: f for f in _features()}
    assert specs["internal_pump_default_limit"].attrs_fn(feats["heating.configuration.internalPumps"]) == {
        "minimum_limit": 20, "maximum_limit": 95,
    }


async def test_translation_placeholders_for_circuits_and_burners() -> None:
    specs = _specs()
    assert specs["burner_0_demand_temperature"].translation_key == "burner_demand_temperature"
    assert specs["burner_0_demand_temperature"].placeholders == {"burner": "0"}
    assert specs["circuit_0_supply_temperature_max"].translation_key == "circuit_supply_temperature_max"
    assert specs["circuit_0_program_comfortCoolingEnergySaving"].translation_key == (
        "circuit_program_comfortcoolingenergysaving"
    )


async def test_statistics_total_and_classes() -> None:
    spec = _specs()["ignition_time_statistics"]
    feat = next(f for f in _features() if f["feature"] == spec.feature)
    assert spec.value_fn(feat) == 45
    attrs = spec.attrs_fn(feat)
    assert attrs["class_4"] == 14
    assert attrs["class_1_last"] is None  # 1970 = never
    assert attrs["class_5_last"] == "2026-12-01T06:00:00.000Z"
    assert attrs["last"] == "2026-12-01T06:00:00.000Z"
    assert _value(_specs()["water_pressure_peaks"]) == 0


@pytest.mark.parametrize(("pressure", "outside"), [(1.6, False), (1.0, False), (2.0, False), (0.8, True), (2.3, True)])
async def test_system_pressure_against_the_configured_range(pressure: float, outside: bool) -> None:
    features = [PRESSURE_TOTAL, feature("heating.sensors.pressure.supply", {"value": num(pressure, "bar")})]
    spec = _specs(features)["system_pressure_outside_normal_range"]
    assert spec.inputs == ("heating.sensors.pressure.supply",)
    assert _value(spec, features) is outside
    attrs = spec.attrs_fn(*features)
    assert (attrs["lower_limit"], attrs["upper_limit"], attrs["maximum_pressure"]) == (1.0, 2.0, 2.7)


async def test_system_pressure_unknown_without_a_range() -> None:
    total = feature("heating.configuration.pressure.total", {"maximumPressure": num(2.7, "bar")})
    supply = feature("heating.sensors.pressure.supply", {"value": num(1.6, "bar")})
    spec = _specs([total, supply])["system_pressure_outside_normal_range"]
    assert spec.value_fn(total, supply) is None


async def test_new_gas_type_feature_wins() -> None:
    features = [
        feature("heating.configuration.gasType", {"value": {"type": "string", "value": "EGas"}}),
        feature("heating.gas.configuration.type", {"value": {"type": "string", "value": "LLGas"}}),
    ]
    specs = [s for s in build_specs(device(features)) if s.key == "gas_type"]
    assert len(specs) == 1
    assert specs[0].feature == "heating.gas.configuration.type"


async def test_hysteresis_only_with_a_single_value() -> None:
    features = [feature("heating.dhw.temperature.hysteresis",
                        {"switchOnValue": num(3, "kelvin"), "switchOffValue": num(3, "kelvin")})]
    assert "dhw_hysteresis" not in _specs(features)


# ------------------------------------------------------------ program switch

FORCED = "heating.circuits.1.operating.programs.forcedLastFromSchedule"


def _forced(active: bool = False, activate: bool = True, deactivate: bool = False, commands: bool = True) -> dict:
    cmds = {
        "activate": {"isExecutable": activate, "params": {}},
        "deactivate": {"isExecutable": deactivate, "params": {}},
    } if commands else {}
    return feature(FORCED, {"active": {"type": "boolean", "value": active}}, commands=cmds)


async def test_switch_only_with_both_commands() -> None:
    assert forced_program_circuits(device([_forced()])) == ["1"]
    assert program_switch_keys(device([_forced()])) == {"circuit_1_hold_schedule_program"}
    assert forced_program_circuits(device([_forced(commands=False)])) == []


async def _cancel(coordinator: FakeCoordinator) -> None:
    for task in coordinator.config_entry.tasks:
        task.cancel()
    await asyncio.gather(*coordinator.config_entry.tasks, return_exceptions=True)


async def test_switch_sends_activate_and_shows_it_at_once() -> None:
    dev = device([_forced()])
    core = core_device()
    coordinator = FakeCoordinator({dev.identifier: dev}, {dev.identifier: core})
    (switch,) = program_switches(coordinator, dev)
    assert isinstance(switch, HoldScheduleProgramSwitch)
    assert switch.unique_id == "gw_dev-extras-circuit_1_hold_schedule_program"
    assert switch.translation_placeholders == {"circuit": "1"}
    switch.hass = FakeHass()
    assert switch.is_on is False
    await switch.async_turn_on()
    assert core.api.calls == [(FORCED, "activate", {})]
    assert switch.is_on is True
    await _cancel(coordinator)


async def test_switch_refuses_a_command_the_boiler_does_not_allow_now() -> None:
    dev = device([_forced(active=True, activate=False, deactivate=False)])
    core = core_device()
    coordinator = FakeCoordinator({dev.identifier: dev}, {dev.identifier: core})
    (switch,) = program_switches(coordinator, dev)
    switch.hass = FakeHass()
    with pytest.raises(ServiceValidationError):
        await switch.async_turn_off()
    assert core.api.calls == []
