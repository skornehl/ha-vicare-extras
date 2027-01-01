"""Second round of the Viessmann data point list: mostly gas and oil boilers."""

from __future__ import annotations

import pytest

from custom_components.vicare_extras.const import is_covered
from custom_components.vicare_extras.datapoint_catalog import Catalog, new_datapoints
from custom_components.vicare_extras.descriptions import build_specs

from .common import device, feature, num

ACTIVE = {"active": {"type": "boolean", "value": True}}


def _status(value: str) -> dict:
    return {"status": {"type": "string", "value": value}}


def boiler_features() -> list[dict]:
    """Shapes from PyViCare's fixtures where there is one, else the documented single value."""
    logbook = [{"actor": "SEK_PUMPE1", "event": "Inverter_CPU_error", "status": 0,
                "timestamp": "2025-10-13T07:51:15.000Z"}]
    schedule = {**ACTIVE, "entries": {"type": "Schedule", "value": {"mon": [{"start": "04:30", "end": "20:00",
                                                                             "mode": "on", "position": 0}]}}}
    return [
        feature("device.messages.logbook", {"entries": {"type": "array", "value": logbook}}),
        feature("device.status", _status("OK")),
        feature("device.maintenance", ACTIVE),
        feature("device.messages.errors.counter.d6", {"value": num(2)}),
        feature("device.demand.external", ACTIVE),
        feature("tcu.features.wirelessRemoteController", ACTIVE),
        feature("heating.burners.0.errorStatus", {**_status("ok"), "errorCode": num(0)}),
        feature("heating.burners.0.demand.modulation", {"value": num(42, "percent")}),
        feature("heating.burners.0.preConditions", _status("desired")),
        feature("heating.burners.0.sensors.o2", {**_status("connected"), "value": num(5.1, "percent")}),
        feature("heating.flue.sensors.temperature.main", {**_status("connected"), "value": num(87.3, "celsius")}),
        feature("heating.flue.sensors.o2.lambda", {**_status("connected"), "value": num(12.9, "percent")}),
        feature("heating.burners.modulation.total", {"value": num(60, "percent")}),
        feature("heating.boiler.sensors.temperature.commonReturn", {**_status("connected"), "value": num(35)}),
        feature("heating.temperature.commonSupply", {"value": num(55, "celsius")}),
        feature("heating.sensors.temperature.systemReturn", {"value": num(33, "celsius")}),
        feature("heating.increasedReturn.temperature", {"value": num(19, "celsius")}),
        feature("heating.sensors.temperature.increasedReturn", {"value": num(21, "celsius")}),
        feature("heating.boiler.pumps.circuit", _status("on")),
        feature("heating.dhw.pumps.secondary", _status("off")),
        feature("heating.configuration.internalPumpOne",
                {"defaultLimit": num(95, "percent"), "maximumLimit": num(100, "percent"),
                 "minimumLimit": num(0, "percent")}),
        feature("heating.configuration.internalPumpTwo",
                {"defaultLimit": num(90, "percent"), "maximumLimit": num(100, "percent"),
                 "minimumLimit": num(20, "percent")}),
        feature("heating.configuration.flow.temperature.min", {"value": num(15, "celsius")}),
        feature("heating.configuration.flow.temperature.max", {"value": num(60, "celsius")}),
        feature("heating.configuration.dhw.temperature.dhwCylinder.max", {"value": num(50, "celsius")}),
        feature("heating.dhw.sensors.dhwCylinder.rustSurveillance.anode",
                {**_status("connected"), "value": num(0.804, "milliAmpere")}),
        feature("heating.dhw.dhwCylinder.frostprotection", _status("off")),
        feature("heating.circuits.0.zone.mode", {"active": {"type": "boolean", "value": False}}),
        feature("heating.circuits.0.zone.demand", ACTIVE),
        feature("heating.circuits.0.heating.hysteresis.switch",
                {"switchOnValue": num(2, "kelvin"), "switchOffValue": num(2, "kelvin")}),
        feature("heating.circuits.0.cooling.hysteresis",
                {"activationThreshold": num(3, "kelvin"), "deactivationThreshold": num(1, "kelvin")}),
        feature("heating.cop.photovoltaic", {"value": num(3.1, "")}),
        feature("heating.seer.cooling", {"value": num(4.2, "")}),
        feature("heating.outdoor.defrosting.thermalEnergy", {"value": num(1.5, "kilowattHour")}),
        feature("heating.solar.power.cumulativeProduced", {"value": num(1234, "kilowattHour")}),
        feature("heating.circuits.0.circulation.secondaryPump", _status("off")),
        feature("heating.circuits.0.sensors.humidity.dewpoint", _status("ok")),
        feature("heating.circuits.0.sensors.temperature.room", {**_status("connected"), "value": num(20.5, "celsius")}),
        feature("heating.circuits.0.dhw.schedule", schedule),
    ]


def _specs(features: list[dict] | None = None) -> dict:
    return {s.key: s for s in build_specs(device(boiler_features() if features is None else features))}


def _feat(name: str) -> dict:
    return next(f for f in boiler_features() if f["feature"] == name)


async def test_every_boiler_data_point_gets_a_curated_entity_and_no_generic_one() -> None:
    specs = _specs()
    expected = {
        "messages_logbook", "device_status", "maintenance_mode", "d6_errors", "external_demand",
        "wireless_remote_controller", "burner_0_error_status", "burner_0_target_modulation",
        "burner_0_start_preconditions", "burner_0_oxygen", "flue_gas_temperature", "flue_gas_oxygen",
        "burners_total_modulation", "common_return_temperature", "common_supply_target_temperature",
        "system_return_temperature", "return_boost_target_temperature", "return_boost_temperature",
        "boiler_circuit_pump", "dhw_pump_secondary", "internal_pump_one_default_limit",
        "internal_pump_two_default_limit", "flow_temperature_min", "flow_temperature_max",
        "dhw_cylinder_max_temperature", "anode_current", "dhw_cylinder_frost_protection",
        "circuit_0_zone_connected", "circuit_0_zone_demand", "circuit_0_heating_hysteresis_switch_on",
        "circuit_0_cooling_hysteresis_activation", "circuit_0_cooling_hysteresis_deactivation",
        "cop_photovoltaic", "seer_cooling", "defrosting_thermal_energy", "solar_yield_total",
        "circuit_0_heating_hysteresis_switch_off", "circuit_0_secondary_pump", "circuit_0_dew_point_detector",
        "circuit_0_room_temperature_sensor_status", "circuit_0_dhw_schedule", "circuit_0_dhw_schedule_today",
    }
    assert expected <= set(specs), expected - set(specs)
    assert not [s.key for s in specs.values() if s.key.startswith("x_")]


async def test_a_property_that_is_not_there_keeps_the_generic_entity() -> None:
    """Without a fixture the property name is a guess: no curated entity, the generic one stays."""
    odd = feature("device.maintenance", {"state": {"type": "string", "value": "due"}})
    specs = _specs([odd])
    assert "maintenance_mode" not in specs
    assert "x_device_maintenance_state" in specs


async def test_values_units_and_attributes() -> None:
    specs = _specs()
    flue = specs["flue_gas_temperature"]
    assert flue.unit == "°C" and flue.device_class == "temperature"
    assert flue.value_fn(_feat(flue.feature)) == 87.3
    assert flue.attrs_fn(_feat(flue.feature)) == {"status": "connected"}
    anode = specs["anode_current"]
    assert anode.unit == "mA" and anode.device_class == "current"
    assert specs["flue_gas_oxygen"].unit == "%"
    error = specs["burner_0_error_status"]
    assert error.value_fn(_feat(error.feature)) == "ok"
    assert error.attrs_fn(_feat(error.feature)) == {"error_code": 0}
    assert specs["boiler_circuit_pump"].value_fn(_feat("heating.boiler.pumps.circuit")) is True
    assert specs["dhw_pump_secondary"].value_fn(_feat("heating.dhw.pumps.secondary")) is False
    assert specs["circuit_0_zone_connected"].device_class == "connectivity"
    assert specs["circuit_0_heating_hysteresis_switch_on"].unit == "K"
    cooling = specs["circuit_0_cooling_hysteresis_activation"]
    assert cooling.unit == "K" and cooling.diagnostic
    assert cooling.value_fn(_feat(cooling.feature)) == 3
    cooling = specs["circuit_0_cooling_hysteresis_deactivation"]
    assert cooling.value_fn(_feat(cooling.feature)) == 1
    for key, value in (("cop_photovoltaic", 3.1), ("seer_cooling", 4.2)):
        assert not specs[key].unit and specs[key].state_class == "measurement"
        assert specs[key].value_fn(_feat(specs[key].feature)) == value
    assert specs["messages_logbook"].value_fn(_feat("device.messages.logbook")) == 1
    assert specs["d6_errors"].state_class == "total_increasing"


async def test_defrosting_energy_uses_the_unit_of_the_device() -> None:
    fname = "heating.outdoor.defrosting.thermalEnergy"
    for reported, unit, device_class in (
        ("kilowattHour", "kWh", "energy"),
        ("wattHour", "Wh", "energy"),
        ("", None, None),
        ("somethingNew", "somethingNew", None),
    ):
        feat = feature(fname, {"value": num(1.5, reported)})
        spec = _specs([feat])["defrosting_thermal_energy"]
        assert (spec.unit, spec.device_class, spec.state_class) == (unit, device_class, None)
        assert spec.value_fn(feat) == 1.5


async def test_defrosting_energy_is_not_reported_as_new() -> None:
    feat = feature("heating.outdoor.defrosting.thermalEnergy", {"value": num(1.5, "kilowattHour")})
    assert new_datapoints(device([feat]), Catalog({})) == {}
    odd = feature("heating.outdoor.defrosting.thermalEnergy", {"other": num(1.5, "kilowattHour")})
    assert "defrosting_thermal_energy" not in _specs([odd])


async def test_solar_yield_total_has_statistics_only_as_energy() -> None:
    fname = "heating.solar.power.cumulativeProduced"
    for reported, unit, device_class, state_class in (
        ("kilowattHour", "kWh", "energy", "total_increasing"),
        ("wattHour", "Wh", "energy", "total_increasing"),
        ("", None, None, None),
    ):
        feat = feature(fname, {"value": num(1234, reported)})
        spec = _specs([feat])["solar_yield_total"]
        assert (spec.unit, spec.device_class, spec.state_class) == (unit, device_class, state_class)
        assert spec.value_fn(feat) == 1234
        assert new_datapoints(device([feat]), Catalog({})) == {}


async def test_translation_keys() -> None:
    specs = _specs()
    assert specs["burner_0_oxygen"].translation_key == "burner_oxygen"
    assert specs["burner_0_oxygen"].placeholders == {"burner": "0"}
    assert specs["circuit_0_dhw_schedule_today"].translation_key == "circuit_dhw_schedule_today"
    assert specs["circuit_0_heating_hysteresis_switch_off"].translation_key == (
        "circuit_heating_hysteresis_switch_off"
    )


async def test_new_dhw_cylinder_maximum_feature_wins() -> None:
    features = [
        feature("heating.configuration.dhw.temperature.dhwCylinder.max", {"value": num(50, "celsius")}),
        feature("heating.dhw.configuration.temperature.dhwCylinder.max", {"value": num(55, "celsius")}),
    ]
    specs = [s for s in build_specs(device(features)) if s.key == "dhw_cylinder_max_temperature"]
    assert [s.feature for s in specs] == ["heating.dhw.configuration.temperature.dhwCylinder.max"]


async def test_core_coverage_follows_ha_2026_11() -> None:
    for name in (
        "heating.bufferCylinder.sensors.temperature.top",
        "heating.dhw.sensors.temperature.dhwCylinder.top",
        "heating.sensors.volumetricFlow.allengra",
        "heating.boiler.pumps.circuit.power.current",
        "heating.compressors.0.statistics",
        "ventilation.sensors.temperature.supply",
    ):
        assert is_covered(name), name
    # Read by the core only device-wide, see const.py.
    assert not is_covered("heating.circuits.0.temperature")
    assert not is_covered("heating.boiler.pumps.circuit")


ROOM = "heating.circuits.{}.sensors.temperature.room"


async def test_room_sensor_status_per_circuit() -> None:
    specs = _specs([
        feature(ROOM.format(0), {**_status("connected"), "value": num(20.5, "celsius")}),
        feature(ROOM.format(1), _status("notConnected")),
        # What a circuit without a room sensor looks like.
        {**feature(ROOM.format(2)), "isEnabled": False},
        # Temperature only: nothing to show, the core has it.
        feature(ROOM.format(3), {"value": num(19.5, "celsius")}),
    ])
    assert set(specs) == {f"circuit_{n}_room_temperature_sensor_status" for n in (0, 1)}
    spec = specs["circuit_0_room_temperature_sensor_status"]
    assert spec.platform == "sensor" and spec.diagnostic and spec.enabled_default
    assert spec.translation_key == "circuit_room_temperature_sensor_status"
    assert spec.placeholders == {"circuit": "0"}
    # The temperature must not become an attribute.
    assert spec.attrs_fn is None


@pytest.mark.parametrize(
    ("properties", "expected"),
    [
        (_status("connected"), "connected"),
        (_status("notConnected"), "notConnected"),
        (_status("somethingNew"), "somethingNew"),
        ({"status": {"type": "string", "value": None}}, None),
        ({"status": {"type": "string"}}, None),
        ({}, None),
    ],
)
async def test_room_sensor_status_values(properties: dict, expected: str | None) -> None:
    """Every value is passed on as it comes; a missing one is unknown."""
    name = ROOM.format(0)
    spec = _specs([feature(name, _status("connected"))])["circuit_0_room_temperature_sensor_status"]
    assert spec.value_fn(feature(name, properties)) == expected
