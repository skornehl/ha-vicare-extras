"""Tests for the Weiche between ViCare Extras and the core vicare integration."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from custom_components.vicare_extras import core_overlap as co
from custom_components.vicare_extras.coordinator import ExtrasDevice
from custom_components.vicare_extras.descriptions import build_specs
from custom_components.vicare_extras.hygiene import hygiene_keys
from custom_components.vicare_extras.programs import program_switch_keys

PUMP_FEATURES = {
    "heating.boiler.pumps.internal": {
        "properties": {"status": {"type": "string", "value": "on"}}
    },
    "heating.boiler.pumps.internal.target": {
        "properties": {"value": {"type": "number", "value": 55, "unit": "percent"}}
    },
    "heating.boiler.pumps.internal.current": {
        "properties": {"value": {"type": "number", "value": 50, "unit": "percent"}}
    },
}

CORE_WITH_PUMP = frozenset(
    {
        ("binary_sensor", "boiler_internal_pump_active"),
        ("sensor", "boiler_internal_pump_target_modulation"),
        ("sensor", "boiler_internal_pump_modulation"),
    }
)


def _device() -> ExtrasDevice:
    return ExtrasDevice("gateway_device", "E3_Vitodens_200", dict(PUMP_FEATURES))


def _keys(core_keys, created=None) -> set[str]:
    return {spec.key for spec in build_specs(_device(), None, co.taken_over(core_keys, created))}


async def test_description_keys_only_takes_entity_descriptions() -> None:
    """Only objects with a key and a translation_key count."""
    module = SimpleNamespace(
        SENSORS=(
            SimpleNamespace(key="a", translation_key="a"),
            SimpleNamespace(key="b", translation_key=None),
        ),
        OTHER=[SimpleNamespace(key="c")],  # no translation_key: not a description
        NAMES=("x", "y"),
        SINGLE=SimpleNamespace(key="d", translation_key="d"),  # not in a list
    )
    assert co.description_keys(module) == {"a", "b"}


async def test_taken_over_without_core_keys() -> None:
    assert co.taken_over(frozenset()) == (frozenset(), frozenset())


async def test_taken_over_with_pump_in_core() -> None:
    skip, features = co.taken_over(CORE_WITH_PUMP)
    assert skip == {"boiler_pump_internal", "boiler_pump_internal_target"}
    assert features == {
        "heating.boiler.pumps.internal",
        "heating.boiler.pumps.internal.target",
        "heating.boiler.pumps.internal.current",
    }


async def test_taken_over_partial_core() -> None:
    """A core that only has the binary sensor skips only that entity."""
    skip, features = co.taken_over(frozenset({("binary_sensor", "boiler_internal_pump_active")}))
    assert skip == {"boiler_pump_internal"}
    assert features == {"heating.boiler.pumps.internal"}


async def test_build_specs_old_core_keeps_pump_entities() -> None:
    keys = _keys(frozenset())
    assert {"boiler_pump_internal", "boiler_pump_internal_target"} <= keys
    # .current has no curated spec and stays a generic diagnostic.
    assert "x_heating_boiler_pumps_internal_current_value" in keys


async def test_build_specs_new_core_skips_pump_entities() -> None:
    keys = _keys(CORE_WITH_PUMP)
    assert "boiler_pump_internal" not in keys
    assert "boiler_pump_internal_target" not in keys
    # Nothing comes back through the generic layer either.
    assert not any("pumps_internal" in key for key in keys)


async def test_build_specs_unrelated_core_keys_change_nothing() -> None:
    assert _keys(frozenset({("sensor", "outside_temperature")})) == _keys(frozenset())


async def test_build_specs_keeps_entities_the_core_did_not_create() -> None:
    """New core, but this device has no core pump entity: Extras keeps its own."""
    assert _keys(CORE_WITH_PUMP, lambda platform, key: False) == _keys(frozenset())


async def test_taken_over_only_what_the_core_created() -> None:
    created = {("binary_sensor", "boiler_internal_pump_active")}
    skip, features = co.taken_over(CORE_WITH_PUMP, lambda p, k: (p, k) in created)
    assert skip == {"boiler_pump_internal"}
    assert features == {"heating.boiler.pumps.internal"}


class _Registry:
    def __init__(self, entries):
        self.entities = {e.entity_id: e for e in entries}
        self.removed: list[str] = []

    def async_get_entity_id(self, domain, platform, unique_id):
        for e in self.entities.values():
            if (e.domain, e.platform, e.unique_id) == (domain, platform, unique_id):
                return e.entity_id
        return None

    def async_remove(self, entity_id):
        self.removed.append(entity_id)


def _entry(entity_id, platform, unique_id):
    return SimpleNamespace(
        entity_id=entity_id, domain=entity_id.split(".")[0], platform=platform, unique_id=unique_id
    )


async def test_core_entity_exists() -> None:
    registry = _Registry(
        [
            _entry("binary_sensor.pump", "vicare", "gw_dev-boiler_internal_pump_active"),
            _entry("sensor.burner", "vicare", "gw_dev-burner_modulation-0"),
            _entry("sensor.extras", "vicare_extras", "gw_dev-boiler_internal_pump_modulation"),
        ]
    )
    assert co.core_entity_exists(registry, "gw_dev", "binary_sensor", "boiler_internal_pump_active")
    assert co.core_entity_exists(registry, "gw_dev", "sensor", "burner_modulation")  # component
    assert not co.core_entity_exists(registry, "gw_other", "binary_sensor", "boiler_internal_pump_active")
    # Only the core platform counts, and the platform domain must match.
    assert not co.core_entity_exists(registry, "gw_dev", "sensor", "boiler_internal_pump_modulation")
    assert not co.core_entity_exists(registry, "gw_dev", "sensor", "boiler_internal_pump_active")


async def test_device_overlap_uses_registry(monkeypatch) -> None:
    registry = _Registry([_entry("binary_sensor.pump", "vicare", "gw_dev-boiler_internal_pump_active")])
    monkeypatch.setattr(co.er, "async_get", lambda hass: registry)
    skip, features = co.device_overlap(None, CORE_WITH_PUMP, "gw_dev")
    assert skip == {"boiler_pump_internal"}
    assert features == {"heating.boiler.pumps.internal"}
    assert co.device_overlap(None, CORE_WITH_PUMP, "gw_other") == co.NO_OVERLAP
    assert co.device_overlap(None, frozenset(), "gw_dev") == co.NO_OVERLAP


class _Integration:
    def __init__(self, modules=None, error=None):
        self.modules = modules or {}
        self.error = error

    async def async_get_platform(self, platform):
        if self.error:
            raise self.error
        return self.modules[platform]


async def test_async_core_keys_reads_loaded_integration(monkeypatch) -> None:
    sensor = SimpleNamespace(S=(SimpleNamespace(key="outside_temperature", translation_key="x"),))
    binary = SimpleNamespace(B=[SimpleNamespace(key="boiler_internal_pump_active", translation_key="y")])
    switch = SimpleNamespace(
        D=(SimpleNamespace(key="dhw_hygiene", translation_key="dhw_hygiene"),),
        ENTITY_KEYS={"comfort": "quickmode_comfort"},  # a dict, not descriptions
    )
    number = SimpleNamespace(N=(SimpleNamespace(key="dhw_hygiene_temperature", translation_key="t"),))

    async def get(hass, domain):
        assert domain == "vicare"
        return _Integration({"sensor": sensor, "binary_sensor": binary, "switch": switch, "number": number})

    monkeypatch.setattr(co, "async_get_integration", get)
    assert await co.async_core_keys(None) == {
        ("sensor", "outside_temperature"),
        ("binary_sensor", "boiler_internal_pump_active"),
        ("switch", "dhw_hygiene"),
        ("number", "dhw_hygiene_temperature"),
    }


async def test_async_core_keys_reads_every_core_platform(monkeypatch) -> None:
    """Every platform of a takeover is read, and a missing one only skips itself."""
    assert {platform for platform, _, _ in co.CORE_TAKEOVER.values()} <= set(co.CORE_PLATFORMS)
    assert {platform for platform, _, _ in co.CORE_TAKEOVER_CIRCUITS.values()} <= set(co.CORE_PLATFORMS)
    number = SimpleNamespace(N=(SimpleNamespace(key="dhw_hygiene_temperature", translation_key="t"),))

    async def get(hass, domain):
        # An older core without the other platforms (KeyError on import).
        return _Integration({"number": number})

    monkeypatch.setattr(co, "async_get_integration", get)
    assert await co.async_core_keys(None) == {("number", "dhw_hygiene_temperature")}


async def test_async_core_keys_survives_import_errors(monkeypatch) -> None:
    async def broken_platform(hass, domain):
        return _Integration(error=SyntaxError("broken custom vicare"))

    monkeypatch.setattr(co, "async_get_integration", broken_platform)
    assert await co.async_core_keys(None) == frozenset()

    async def no_integration(hass, domain):
        raise RuntimeError("not found")

    monkeypatch.setattr(co, "async_get_integration", no_integration)
    assert await co.async_core_keys(None) == frozenset()


async def test_async_core_keys_reads_installed_core() -> None:
    """Against the installed Home Assistant: the real description keys are found."""
    vicare_sensor = pytest.importorskip("homeassistant.components.vicare.sensor")
    vicare_binary = pytest.importorskip("homeassistant.components.vicare.binary_sensor")
    vicare_number = pytest.importorskip("homeassistant.components.vicare.number")
    vicare_switch = pytest.importorskip("homeassistant.components.vicare.switch")
    assert "outside_temperature" in co.description_keys(vicare_sensor)
    assert "circulationpump_active" in co.description_keys(vicare_binary)
    assert "dhw_temperature" in co.description_keys(vicare_number)
    # Older cores have only the ventilation quickmode switches, without descriptions.
    assert co.description_keys(vicare_switch) <= {"dhw_hygiene"}


async def test_remove_orphaned_entities(monkeypatch) -> None:
    entries = [
        _entry("sensor.keep", "vicare_extras", "dev1-extras-keep"),
        _entry("sensor.pump_current", "vicare_extras", "dev1-extras-x_heating_boiler_pumps_internal_current_value"),
        _entry("sensor.gone_dev", "vicare_extras", "dev2-extras-anything"),
        _entry("sensor.similar", "vicare_extras", "dev10-extras-other"),
    ]
    registry = _Registry(entries)
    monkeypatch.setattr(co.er, "async_get", lambda hass: registry)
    monkeypatch.setattr(co.er, "async_entries_for_config_entry", lambda reg, entry_id: entries)
    removed = co.remove_orphaned_entities(None, "entry", {"dev1": {"dev1-extras-keep"}})
    # dev2 / dev10 have no current data here: never touched.
    assert [entity.entity_id for entity in removed] == ["sensor.pump_current"]
    assert registry.removed == ["sensor.pump_current"]


async def test_unique_ids() -> None:
    assert co.unique_ids("dev", ["a", "b"]) == {"dev-extras-a", "dev-extras-b"}


async def test_takeover_targets_name_one_core_entity_each() -> None:
    registry = _Registry(
        [
            _entry("binary_sensor.pump", "vicare", "gw_dev-boiler_internal_pump_active"),
            _entry("sensor.supply_1", "vicare", "gw_dev-target_supply_temperature-1"),
            # Two burners: the device value has no single core entity.
            _entry("sensor.stops_0", "vicare", "gw_dev-burner_stops_normal_stop-0"),
            _entry("sensor.stops_1", "vicare", "gw_dev-burner_stops_normal_stop-1"),
            # A disabled core entity takes nothing over.
            SimpleNamespace(
                entity_id="sensor.target",
                domain="sensor",
                platform="vicare",
                unique_id="gw_dev-boiler_target_temperature",
                disabled_by="user",
            ),
        ]
    )
    core_keys = frozenset(
        {
            ("binary_sensor", "boiler_internal_pump_active"),
            ("sensor", "target_supply_temperature"),
            ("sensor", "burner_stops_normal_stop"),
            ("sensor", "boiler_target_temperature"),
        }
    )
    assert co.takeover_targets(registry, "gw_dev", core_keys) == {
        "gw_dev-extras-boiler_pump_internal": ("binary_sensor", "gw_dev-boiler_internal_pump_active"),
        "gw_dev-extras-circuit_1_target_supply_temperature": (
            "sensor",
            "gw_dev-target_supply_temperature-1",
        ),
    }
    # A core without the description keys takes nothing over.
    assert co.takeover_targets(registry, "gw_dev", frozenset()) == {}
    assert co.takeover_targets(registry, "gw_other", core_keys) == {}


async def test_issue_moves_survive_broken_data() -> None:
    move = {"old": "sensor.a", "domain": "sensor", "unique_id": "dev-a", "core": "sensor.b"}
    assert co.issue_moves({"moves": json.dumps([move, {"old": ""}, "x"])}) == [move]
    for data in (None, {}, {"moves": None}, {"moves": "not json"}, {"moves": 3}):
        assert co.issue_moves(data) == []


async def test_format_moves() -> None:
    moves = [
        {"old": "sensor.a", "domain": "sensor", "unique_id": "dev-a", "core": "sensor.b"},
        {"old": "sensor.c", "domain": "sensor", "unique_id": "dev-c", "core": None},
    ]
    assert co.format_moves(moves) == "- `sensor.a` → `sensor.b`\n- `sensor.c` → `dev-c`"
    assert co.format_moves(moves, {"sensor.a": "sensor.new"}).startswith("- `sensor.a` → `sensor.new`")


# The values of the core pull requests in CORE_TAKEOVER and CORE_TAKEOVER_CIRCUITS,
# as a gas boiler with two heating circuits reports them.
TAKEOVER_FEATURES = {
    **PUMP_FEATURES,
    "heating.operating.programs.holiday": {
        "properties": {
            "active": {"type": "boolean", "value": False},
            "start": {"type": "string", "value": ""},
            "end": {"type": "string", "value": ""},
        }
    },
    "heating.operating.programs.holidayAtHome": {
        "properties": {
            "active": {"type": "boolean", "value": False},
            "start": {"type": "string", "value": ""},
            "end": {"type": "string", "value": ""},
        }
    },
    "heating.dhw.hygiene": {
        "properties": {
            "enabled": {"type": "boolean", "value": True},
            "active": {"type": "boolean", "value": False},
        }
    },
    "heating.dhw.temperature.hygiene": {
        "properties": {"value": {"type": "number", "value": 60, "unit": "celsius"}}
    },
    "heating.dhw.hygiene.trigger": {
        "properties": {
            "startHour": {"type": "number", "value": 3},
            "startMinute": {"type": "number", "value": 0},
            "weekdays": {"type": "array", "value": ["Sat"]},
        }
    },
    "heating.boiler.temperature": {
        "properties": {"value": {"type": "number", "value": 54, "unit": "celsius"}}
    },
    "device.lock.malfunction": {"properties": {"active": {"type": "boolean", "value": False}}},
    "device.lock.external": {"properties": {"active": {"type": "boolean", "value": False}}},
    "heating.circuits.0.temperature": {
        "properties": {"value": {"type": "number", "value": 42, "unit": "celsius"}}
    },
    "heating.circuits.1.temperature": {
        "properties": {"value": {"type": "number", "value": 35, "unit": "celsius"}}
    },
    **{
        f"heating.circuits.{circuit}.operating.programs.forcedLastFromSchedule": {
            "properties": {"active": {"type": "boolean", "value": False}},
            "commands": {"activate": {"isExecutable": True}, "deactivate": {"isExecutable": False}},
        }
        for circuit in ("0", "1")
    },
    **{
        f"heating.heat.production.summary.{circuit}": {
            "properties": {
                period: {"type": "number", "value": 12.5, "unit": "kilowattHour"}
                for period in ("currentDay", "lastSevenDays", "currentMonth", "lastMonth", "currentYear", "lastYear")
            }
        }
        for circuit in ("heating", "dhw")
    },
    "heating.sensors.temperature.hydraulicSeparator": {
        "properties": {
            "status": {"type": "string", "value": "connected"},
            "value": {"type": "number", "value": 41.2, "unit": "celsius"},
        }
    },
    "device.timeseries.burner.stops": {
        "properties": {
            f"{reason}{window}": {"type": "number", "value": 2}
            for reason in (*co.CORE_BURNER_STOP_REASONS, "time")
            for window in ("AllStops", "LastStops")
        }
    },
}

CORE_WITH_EVERYTHING = frozenset(
    {(platform, key) for platform, key, _ in co.CORE_TAKEOVER.values()}
    | {(platform, key) for platform, key, _ in co.CORE_TAKEOVER_CIRCUITS.values()}
)


def _takeover_keys(core_keys, created=None, circuits=None) -> set[str]:
    """Keys of the curated, generic and writable entities Extras creates."""
    dev = ExtrasDevice("gateway_device", "E3_Vitodens_200", dict(TAKEOVER_FEATURES))
    overlap = co.taken_over(core_keys, created, circuits)
    keys = {spec.key for spec in build_specs(dev, None, overlap)}
    return keys | hygiene_keys(dev, overlap[0]) | program_switch_keys(dev, overlap[0])


async def test_every_takeover_names_a_curated_entity() -> None:
    """A key in the mapping that Extras does not create would never skip anything."""
    keys = _takeover_keys(frozenset())
    assert set(co.CORE_TAKEOVER) <= keys
    for template in co.CORE_TAKEOVER_CIRCUITS:
        assert {template.format(circuit=c) for c in ("0", "1")} <= keys


async def test_a_new_core_takes_over_everything_it_created() -> None:
    keys = _takeover_keys(CORE_WITH_EVERYTHING, circuits=lambda platform, key: {"0", "1"})
    assert not keys & set(co.CORE_TAKEOVER)
    assert not any(key.endswith(("_target_supply_temperature", "_hold_schedule_program")) for key in keys)
    # The core has the switch only: that the program runs is still shown here.
    assert {"circuit_0_program_forcedLastFromSchedule", "circuit_1_program_forcedLastFromSchedule"} <= keys
    # The features do not come back as generic diagnostics, one per property.
    feats = [f for _, _, fs in co.CORE_TAKEOVER.values() for f in fs]
    feats += [f.format(circuit=c) for _, _, fs in co.CORE_TAKEOVER_CIRCUITS.values() for f in fs for c in ("0", "1")]
    for feat in feats:
        generic = {f"x_{feat.replace('.', '_')}_{name}" for name in TAKEOVER_FEATURES[feat]["properties"]}
        assert not keys & generic, feat
    # The pump's current output has no core entity in this core: it stays generic.
    assert "x_heating_boiler_pumps_internal_current_value" in keys
    # The core has the total of each stop reason; the last stops and the runtime stay.
    assert not any(key.startswith("burner_stops_") and key.endswith("_allstops") and "time" not in key for key in keys)
    assert {"burner_stops_normalStop_laststops", "burner_stops_time_allstops", "burner_stops_time_laststops"} <= keys
    # Legionella protection: its start and starting it now stay writable entities of Extras.
    assert {"dhw_hygiene_activate", "dhw_hygiene_day", "dhw_hygiene_time"} <= keys


async def test_circuits_are_taken_over_one_by_one() -> None:
    """The core created circuit 0 only: circuit 1 keeps its Extras entity."""
    core_keys = frozenset({("sensor", "target_supply_temperature")})
    skip, features = co.taken_over(core_keys, None, lambda platform, key: {"0"})
    assert skip == {"circuit_0_target_supply_temperature"}
    assert features == {"heating.circuits.0.temperature"}
    keys = _takeover_keys(core_keys, circuits=lambda platform, key: {"0"})
    assert "circuit_0_target_supply_temperature" not in keys
    assert "circuit_1_target_supply_temperature" in keys
    # Without the registry no circuit is left out.
    assert co.taken_over(core_keys) == (frozenset(), frozenset())


async def test_core_components() -> None:
    registry = _Registry(
        [
            _entry("sensor.c0", "vicare", "gw_dev-target_supply_temperature-0"),
            _entry("sensor.c1", "vicare", "gw_dev-target_supply_temperature-1"),
            _entry("sensor.other", "vicare", "gw_other-target_supply_temperature-0"),
            _entry("sensor.extras", "vicare_extras", "gw_dev-target_supply_temperature-2"),
            _entry("sensor.device", "vicare", "gw_dev-target_supply_temperature"),
        ]
    )
    assert co.core_components(registry, "gw_dev", "sensor", "target_supply_temperature") == {"0", "1"}
    assert co.core_components(registry, "gw_dev", "binary_sensor", "target_supply_temperature") == set()


async def test_device_overlap_takes_over_the_circuits_in_the_registry(monkeypatch) -> None:
    registry = _Registry([_entry("sensor.c1", "vicare", "gw_dev-target_supply_temperature-1")])
    monkeypatch.setattr(co.er, "async_get", lambda hass: registry)
    skip, features = co.device_overlap(None, frozenset({("sensor", "target_supply_temperature")}), "gw_dev")
    assert skip == {"circuit_1_target_supply_temperature"}
    assert features == {"heating.circuits.1.temperature"}


async def test_burner_stop_keys_name_the_core_keys() -> None:
    assert co.CORE_TAKEOVER["burner_stops_normalStop_allstops"] == ("sensor", "burner_stops_normal_stop", ())
    assert co.CORE_TAKEOVER["burner_stops_temperatureMonitorIonizationComparison_allstops"][1] == (
        "burner_stops_temperature_monitor_ionization_comparison"
    )


def _disabled(entity_id, platform, unique_id):
    entry = _entry(entity_id, platform, unique_id)
    entry.disabled_by = "integration"
    return entry


async def test_a_disabled_core_entity_leaves_the_extras_entity() -> None:
    """Many core diagnostics are disabled by default: Extras keeps its value until one is enabled."""
    registry = _Registry(
        [
            _disabled("sensor.stops", "vicare", "gw_dev-burner_stops_normal_stop"),
            _disabled("sensor.c0", "vicare", "gw_dev-target_supply_temperature-0"),
            _entry("sensor.c1", "vicare", "gw_dev-target_supply_temperature-1"),
        ]
    )
    assert not co.core_entity_exists(registry, "gw_dev", "sensor", "burner_stops_normal_stop")
    assert co.core_components(registry, "gw_dev", "sensor", "target_supply_temperature") == {"1"}
    registry.entities["sensor.stops"].disabled_by = None
    assert co.core_entity_exists(registry, "gw_dev", "sensor", "burner_stops_normal_stop")


async def test_the_docs_link_every_takeover_to_its_core_pull_request() -> None:
    """docs/core-overlap.md: one row per Extras key."""
    from pathlib import Path

    page = (Path(__file__).parents[1] / "docs" / "core-overlap.md").read_text(encoding="utf-8")
    rows = [line for line in page.splitlines() if line.startswith("| ") and "home-assistant/core/pull/" in line]
    for key in [*co.CORE_TAKEOVER, *co.CORE_TAKEOVER_CIRCUITS]:
        shown = key.replace("{circuit}", "N")
        if key.startswith("burner_stops_") and key.endswith("_allstops"):
            shown = "burner_stops_<reason>_allstops"
        assert any(f"`{shown}`" in row for row in rows), f"docs/core-overlap.md has no row with a core PR link for {key}"
    generic = [row for row in rows if row.startswith("| generic ")]
    for feats in [*co.CORE_TAKEOVER_GENERIC.values(), *co.CORE_TAKEOVER_GENERIC_PARTS.values()]:
        for feat in feats:
            # The feature, and the property if the core takes only that one.
            shown = [f"`{name}`" for name in feat.replace("{part}", "N").split(" ")]
            assert any(all(name in row for name in shown) for row in generic), (
                f"docs/core-overlap.md has no row with a core PR link for {feat}"
            )


CORE_WITH_LEGIONELLA_CONTROLS = frozenset({("switch", "dhw_hygiene"), ("number", "dhw_hygiene_temperature")})


async def test_legionella_controls_are_taken_over() -> None:
    """The core switch and number replace the writable Extras ones; the rest of legionella protection stays."""
    skip, features = co.taken_over(CORE_WITH_LEGIONELLA_CONTROLS)
    assert skip == {"dhw_hygiene_enabled", "dhw_hygiene_temperature"}
    assert features == {"heating.dhw.hygiene", "heating.dhw.temperature.hygiene"}
    keys = _takeover_keys(CORE_WITH_LEGIONELLA_CONTROLS)
    assert not keys & skip
    assert {"dhw_hygiene_active", "dhw_hygiene_activate", "dhw_hygiene_day", "dhw_hygiene_time"} <= keys
    # An older core keeps them in Extras.
    assert skip <= _takeover_keys(frozenset())


async def test_legionella_controls_only_where_the_core_created_them() -> None:
    created = {("number", "dhw_hygiene_temperature")}
    skip, features = co.taken_over(CORE_WITH_LEGIONELLA_CONTROLS, lambda p, k: (p, k) in created)
    assert skip == {"dhw_hygiene_temperature"}
    assert features == {"heating.dhw.temperature.hygiene"}
    keys = _takeover_keys(CORE_WITH_LEGIONELLA_CONTROLS, lambda p, k: (p, k) in created)
    assert "dhw_hygiene_enabled" in keys
    assert "dhw_hygiene_temperature" not in keys


async def test_takeover_targets_of_the_legionella_controls() -> None:
    """The switch, the number and the running binary sensor each name their own core entity."""
    registry = _Registry(
        [
            _entry("binary_sensor.running", "vicare", "gw_dev-dhw_hygiene_active"),
            _entry("switch.legionella", "vicare", "gw_dev-dhw_hygiene"),
            _entry("number.legionella", "vicare", "gw_dev-dhw_hygiene_temperature"),
        ]
    )
    core_keys = CORE_WITH_LEGIONELLA_CONTROLS | {("binary_sensor", "dhw_hygiene_active")}
    assert co.takeover_targets(registry, "gw_dev", core_keys) == {
        "gw_dev-extras-dhw_hygiene_active": ("binary_sensor", "gw_dev-dhw_hygiene_active"),
        "gw_dev-extras-dhw_hygiene_enabled": ("switch", "gw_dev-dhw_hygiene"),
        "gw_dev-extras-dhw_hygiene_temperature": ("number", "gw_dev-dhw_hygiene_temperature"),
    }


CORE_2026_12_SENSORS = frozenset(
    {
        ("sensor", "heat_production_heating_today"),
        ("sensor", "heat_production_dhw_today"),
        ("sensor", "hydraulic_separator_temperature"),
    }
)


async def test_heat_production_today_and_hydraulic_separator_are_taken_over() -> None:
    """The core has today's heat production; the other periods stay in Extras."""
    skip, features = co.taken_over(CORE_2026_12_SENSORS)
    assert skip == {
        "heat_production_heating_currentDay",
        "heat_production_dhw_currentDay",
        "hydraulic_separator_temperature",
    }
    assert features == {"heating.sensors.temperature.hydraulicSeparator"}
    keys = _takeover_keys(CORE_2026_12_SENSORS)
    assert not keys & skip
    for circuit in ("heating", "dhw"):
        assert {f"heat_production_{circuit}_{p}" for p in ("currentMonth", "currentYear", "lastYear")} <= keys
    assert not any(key.startswith("x_heating_heat_production_summary") for key in keys)
    # Before PyViCare 2.66.0 the core did not create the separator on gas boilers.
    created = {("sensor", "heat_production_heating_today"), ("sensor", "heat_production_dhw_today")}
    keys = _takeover_keys(CORE_2026_12_SENSORS, lambda p, k: (p, k) in created)
    assert "hydraulic_separator_temperature" in keys


async def test_generic_heat_pump_values_leave_with_the_core() -> None:
    feats = {
        "heating.heat.production.current": {
            "properties": {"value": {"type": "number", "value": 3.2, "unit": "kilowatt"}}
        },
        "heating.power.consumption.current": {
            "properties": {"value": {"type": "number", "value": 0.8, "unit": "kilowatt"}}
        },
        "heating.heatingRod.runtime": {
            "properties": {
                "levelOne": {"type": "number", "value": 10, "unit": "seconds"},
                "levelTwo": {"type": "number", "value": 20, "unit": "seconds"},
            }
        },
    }
    dev = ExtrasDevice("gateway_device", "E3_Vitocal_250A", feats)

    def generic(core_keys) -> set[str]:
        return {s.key for s in build_specs(dev, None, co.taken_over(core_keys)) if s.feature in feats}

    assert len(generic(frozenset())) == 4
    core = frozenset(
        {
            ("sensor", "heat_production_current"),
            ("sensor", "heating_rod_runtime_level_one"),
            ("sensor", "heating_rod_runtime_level_two"),
            ("sensor", "power_consumption_current"),
        }
    )
    assert generic(core) == set()


# ---------------------------------------------------------------- generic diagnostics


def _generic_keys(features: dict[str, dict], core_keys, registry: _Registry, monkeypatch) -> set[str]:
    """The generic diagnostics of a device, with these core entities in the registry."""
    monkeypatch.setattr(co.er, "async_get", lambda hass: registry)
    dev = ExtrasDevice("gw_dev", "E3_Device", features)
    return {spec.key for spec in build_specs(dev, None, co.device_overlap(None, frozenset(core_keys), "gw_dev"))}


def _number(*names: str) -> dict:
    return {"properties": {name: {"type": "number", "value": 7} for name in names}}


WATER = {
    "water.softener.salt.level.days": _number("remaining"),
    "water.consumption.flow.current": _number("value"),
    "water.consumption.flow.max": _number("value"),
    "water.consumption.summary": _number("currentDay", "lastSevenDays", "total"),
}
WATER_KEYS = [("sensor", key) for key in ("salt_supply", "water_flow", "water_consumption_today", "water_consumption_total")]


async def test_the_core_takes_single_properties_of_the_water_summary(monkeypatch) -> None:
    """The core does not read lastSevenDays, so that one must not get lost."""
    registry = _Registry([_entry(f"sensor.{key}", "vicare", f"gw_dev-{key}") for _, key in WATER_KEYS])
    assert _generic_keys(WATER, WATER_KEYS, registry, monkeypatch) == {
        "x_water_consumption_flow_max_value",
        "x_water_consumption_summary_lastsevendays",
    }
    # Each on its own: the total is disabled in the core, so it stays.
    registry.entities["sensor.water_consumption_total"].disabled_by = "user"
    assert "x_water_consumption_summary_total" in _generic_keys(WATER, WATER_KEYS, registry, monkeypatch)
    # An older core, or one that did not create them, changes nothing.
    everything = _generic_keys(WATER, [], registry, monkeypatch)
    assert len(everything) == 6
    assert _generic_keys(WATER, WATER_KEYS, _Registry([]), monkeypatch) == everything


async def test_rooms_are_taken_over_one_by_one(monkeypatch) -> None:
    features = {
        f"rooms.{room}.{name}": {"properties": properties}
        for room in ("0", "1")
        for name, properties in {
            "sensors.humidity": {"status": {"type": "string", "value": "connected"}, "value": {"type": "number", "value": 44}},
            "sensors.openWindow": {"value": {"type": "boolean", "value": False}},
            "condensationRisk": {"value": {"type": "boolean", "value": False}},
            "co2": {"concentration": {"type": "number", "value": 600}},
        }.items()
    }
    core = [("sensor", "room_humidity"), ("binary_sensor", "room_window_open"), ("binary_sensor", "room_condensation_risk")]
    # Room 1 has no core window entity, and its condensation risk is disabled there.
    registry = _Registry(
        [
            *[_entry(f"{platform}.{key}_0", "vicare", f"gw_dev-{key}-0") for platform, key in core],
            _entry("sensor.humidity_1", "vicare", "gw_dev-room_humidity-1"),
            _disabled("binary_sensor.risk_1", "vicare", "gw_dev-room_condensation_risk-1"),
        ]
    )
    assert _generic_keys(features, core, registry, monkeypatch) == {
        "x_rooms_0_sensors_humidity_status",
        "x_rooms_0_co2_concentration",
        "x_rooms_1_sensors_humidity_status",
        "x_rooms_1_co2_concentration",
        "x_rooms_1_sensors_openwindow_value",
        "x_rooms_1_condensationrisk_value",
    }


async def test_a_room_sensor_is_no_room(monkeypatch) -> None:
    """A room sensor has `room_humidity` as a device: that says nothing about the rooms of a room control."""
    registry = _Registry([_entry("sensor.humidity", "vicare", "gw_dev-room_humidity")])
    features = {"rooms.0.sensors.humidity": _number("value")}
    assert _generic_keys(features, [("sensor", "room_humidity")], registry, monkeypatch) == {
        "x_rooms_0_sensors_humidity_value"
    }


STRING_KEYS = [("sensor", "photovoltaic_string_{part}_power"), ("sensor", "photovoltaic_string_{part}_voltage")]


async def test_photovoltaic_strings_are_taken_over_one_by_one(monkeypatch) -> None:
    """The number of the string stands inside the core's key. Its voltage is disabled by default."""
    features = {f"photovoltaic.string.{n}.{name}": _number("value") for n in (0, 2) for name in ("power", "voltage")}
    registry = _Registry(
        [
            _entry("sensor.p0", "vicare", "gw_dev-photovoltaic_string_0_power"),
            _disabled("sensor.v0", "vicare", "gw_dev-photovoltaic_string_0_voltage"),
            _entry("sensor.v2", "vicare", "gw_dev-photovoltaic_string_2_voltage"),
            _entry("sensor.other", "vicare", "gw_other-photovoltaic_string_2_power"),
        ]
    )
    assert _generic_keys(features, STRING_KEYS, registry, monkeypatch) == {
        "x_photovoltaic_string_0_voltage_value",
        "x_photovoltaic_string_2_power_value",
    }


async def test_keys_the_core_builds_at_setup(monkeypatch) -> None:
    """The descriptions of the strings are in no tuple of the module, a name in it tells they are there."""
    modules = {"sensor": SimpleNamespace(get_photovoltaic_strings=lambda api: [])}

    async def get_platform(platform):
        return modules.get(platform, SimpleNamespace())

    async def get_integration(hass, domain):
        return SimpleNamespace(async_get_platform=get_platform)

    monkeypatch.setattr(co, "async_get_integration", get_integration)
    assert await co.async_core_keys(None) == frozenset(STRING_KEYS)
    modules.clear()
    assert await co.async_core_keys(None) == frozenset()


async def test_every_generic_takeover_names_a_feature_extras_would_show() -> None:
    """Otherwise an entry does nothing: a wrong feature, or one that is covered or excluded anyway."""
    from custom_components.vicare_extras.const import is_covered, is_excluded

    for feats in [*co.CORE_TAKEOVER_GENERIC.values(), *co.CORE_TAKEOVER_GENERIC_PARTS.values()]:
        for feat in feats:
            name = feat.format(part="0").partition(" ")[0]
            assert not is_covered(name) and not is_excluded(name), feat


def _core_circuit_unique_id(key: str, circuit: str) -> str:
    """The unique ID the installed core gives an entity of a heating circuit."""
    import inspect

    from PyViCare.PyViCareHeatingDevice import HeatingCircuit
    from PyViCare.PyViCareUtils import PyViCareNotSupportedFeatureError

    from homeassistant.components.vicare.entity import ViCareEntity

    class Service:
        def getProperty(self, accessor, name):
            raise PyViCareNotSupportedFeatureError(name)

    api = SimpleNamespace(service=Service(), accessor=None)
    config = SimpleNamespace(
        getConfig=lambda: SimpleNamespace(serial="gw"), getModel=lambda: "E3_Device", getId=lambda: "0"
    )
    component = HeatingCircuit(api, circuit)
    if "device_config" in inspect.signature(ViCareEntity).parameters:
        return ViCareEntity(key, "dev", config, api, component).unique_id
    return ViCareEntity(key, SimpleNamespace(config=config, api=api, serial="dev", name=None), component).unique_id


async def test_unique_ids_of_the_core_name_the_circuit() -> None:
    """core_components() relies on it. It is the same since each circuit has its own device (HA 2027.1)."""
    unique_id = _core_circuit_unique_id("target_supply_temperature", "1")
    registry = _Registry([_entry("sensor.c1", "vicare", unique_id)])
    assert co.core_components(registry, "gw_dev", "sensor", "target_supply_temperature") == {"1"}
