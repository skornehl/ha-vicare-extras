"""Full setup against a fake core ViCare entry (needs the test harness)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EntityCategory
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from custom_components.vicare_extras import expected_unique_ids
from custom_components.vicare_extras.const import (
    CONF_ALLOW_RAW_COMMANDS,
    CONF_IMPORT_ELECTRICITY,
    CONF_IMPORT_GAS,
    DOMAIN,
)
from custom_components.vicare_extras.core_overlap import ISSUE_CORE_TAKEOVER, issue_moves

from .common import FakeCoreCoordinator, feature, num

IDENT = "7633_dev_1"


def _core_device(features: list[dict], core: FakeCoreCoordinator) -> SimpleNamespace:
    service = SimpleNamespace(_cache={"data": features}, _cacheTime=datetime.now())
    api = SimpleNamespace(service=service, setProperty=lambda *args: None)
    config = SimpleNamespace(
        getConfig=lambda: SimpleNamespace(serial="7633"),
        getModel=lambda: "E3_Vitodens_200",
        getId=lambda: "0",
    )
    return SimpleNamespace(api=api, config=config, serial="dev-1", coordinator=core)


def _features() -> list[dict]:
    return [
        feature("heating.boiler.temperature", {"value": num(50, "celsius")}),
        feature("heating.boiler.pumps.internal", {"status": {"type": "string", "value": "on"}}),
        feature("heating.boiler.pumps.internal.current", {"value": num(40, "percent")}),
        feature("heating.gas.consumption.summary.heating", {"currentDay": num(2, "cubicMeter")}),
    ]


def _hygiene_features() -> list[dict]:
    return [
        feature(
            "heating.dhw.hygiene",
            {"enabled": {"type": "boolean", "value": True}, "active": {"type": "boolean", "value": False}},
        ),
        feature("heating.dhw.temperature.hygiene", {"value": num(60, "celsius")}),
        feature(
            "heating.dhw.hygiene.trigger",
            {"startHour": num(3), "startMinute": num(0), "weekdays": {"type": "array", "value": ["Sat"]}},
        ),
    ]


async def _setup(
    hass, options: dict, core_entities: list[tuple[str, str]] = (), features: list[dict] | None = None
):
    hass.config.components.add("vicare")
    core = FakeCoreCoordinator()
    dev = _core_device(_features() if features is None else features, core)
    vicare = MockConfigEntry(domain="vicare")
    vicare.add_to_hass(hass)
    vicare.mock_state(hass, ConfigEntryState.LOADED)
    vicare.runtime_data = SimpleNamespace(devices=[dev])
    registry = er.async_get(hass)
    for domain, key in core_entities:
        registry.async_get_or_create(domain, "vicare", f"{IDENT}-{key}", config_entry=vicare)
    entry = MockConfigEntry(domain=DOMAIN, options=options, minor_version=2)
    entry.add_to_hass(hass)
    return entry, dev, core, registry


def _uid(registry, domain: str, key: str) -> str | None:
    return registry.async_get_entity_id(domain, DOMAIN, f"{IDENT}-extras-{key}")


async def test_setup_creates_entities_and_listens_to_core(extras_hass) -> None:
    hass = extras_hass
    entry, dev, core, registry = await _setup(hass, {"calorific_value": 11.5, CONF_ALLOW_RAW_COMMANDS: False})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert _uid(registry, "sensor", "boiler_target_temperature")
    assert _uid(registry, "binary_sensor", "boiler_pump_internal")
    assert _uid(registry, "sensor", "gas_energy_heating_currentDay")
    assert _uid(registry, "sensor", "api_data_from")
    assert len(core.listeners) == 1

    # A feature appearing later gets its entity without a reload.
    dev.api.service._cache["data"].append(
        feature("heating.sensors.temperature.hydraulicSeparator", {"value": num(40, "celsius")})
    )
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _uid(registry, "sensor", "hydraulic_separator_temperature")

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert core.listeners == []


async def test_core_takeover_removes_extras_entities(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, registry = await _setup(
        hass,
        {CONF_ALLOW_RAW_COMMANDS: False},
        [("binary_sensor", "boiler_internal_pump_active"), ("sensor", "boiler_internal_pump_modulation")],
    )
    # Left over from an older version: both must go.
    registry.async_get_or_create(
        "binary_sensor", DOMAIN, f"{IDENT}-extras-boiler_pump_internal", config_entry=entry
    )
    registry.async_get_or_create(
        "sensor", DOMAIN, f"{IDENT}-extras-x_heating_boiler_pumps_internal_current_value", config_entry=entry
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    keys = await _core_keys(hass)
    if ("binary_sensor", "boiler_internal_pump_active") in keys:
        assert _uid(registry, "binary_sensor", "boiler_pump_internal") is None
    if ("sensor", "boiler_internal_pump_modulation") in keys:
        assert _uid(registry, "sensor", "x_heating_boiler_pumps_internal_current_value") is None
    assert _uid(registry, "sensor", "boiler_target_temperature")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_cleared_calorific_value_removes_gas_energy(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, registry = await _setup(hass, {CONF_ALLOW_RAW_COMMANDS: False})
    registry.async_get_or_create(
        "sensor", DOMAIN, f"{IDENT}-extras-gas_energy_heating_currentDay", config_entry=entry
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _uid(registry, "sensor", "gas_energy_heating_currentDay") is None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def _core_keys(hass):
    from custom_components.vicare_extras.core_overlap import async_core_keys

    return await async_core_keys(hass)


LEGIONELLA_CONTROLS = [("switch", "dhw_hygiene"), ("number", "dhw_hygiene_temperature")]


async def _setup_legionella(hass, monkeypatch):
    """Writable legionella entities of an older Extras, and a core that took the switch and number over."""

    async def core_keys(hass):
        return frozenset(LEGIONELLA_CONTROLS)

    monkeypatch.setattr("custom_components.vicare_extras.async_core_keys", core_keys)
    entry, _, _, registry = await _setup(
        hass, {}, LEGIONELLA_CONTROLS, features=_features() + _hygiene_features()
    )
    for domain, key in (("switch", "dhw_hygiene_enabled"), ("number", "dhw_hygiene_temperature")):
        registry.async_get_or_create(
            domain, DOMAIN, f"{IDENT}-extras-{key}", config_entry=entry, suggested_object_id=f"extras_{key}"
        )
    return entry, registry


async def test_core_takeover_removes_legionella_controls(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    entry, registry = await _setup_legionella(hass, monkeypatch)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # Neither removed and created again by the platforms.
    assert _uid(registry, "switch", "dhw_hygiene_enabled") is None
    assert _uid(registry, "number", "dhw_hygiene_temperature") is None
    assert hass.states.get("switch.extras_dhw_hygiene_enabled") is None
    # Its start and starting it now stay with Extras.
    assert _uid(registry, "button", "dhw_hygiene_activate")
    assert _uid(registry, "select", "dhw_hygiene_day")
    assert _uid(registry, "time", "dhw_hygiene_time")
    assert _uid(registry, "binary_sensor", "dhw_hygiene_active")

    # The repair hands both entity IDs on to the core entities.
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_CORE_TAKEOVER)
    moves = {move["old"]: move for move in issue_moves(issue.data)}
    assert set(moves) == {"switch.extras_dhw_hygiene_enabled", "number.extras_dhw_hygiene_temperature"}
    assert moves["switch.extras_dhw_hygiene_enabled"]["core"] == registry.async_get_entity_id(
        "switch", "vicare", f"{IDENT}-dhw_hygiene"
    )
    assert moves["number.extras_dhw_hygiene_temperature"]["unique_id"] == f"{IDENT}-dhw_hygiene_temperature"
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_disabled_core_switch_leaves_the_extras_switch(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    entry, registry = await _setup_legionella(hass, monkeypatch)
    core_switch = registry.async_get_entity_id("switch", "vicare", f"{IDENT}-dhw_hygiene")
    registry.async_update_entity(core_switch, disabled_by=er.RegistryEntryDisabler.INTEGRATION)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _uid(registry, "switch", "dhw_hygiene_enabled")
    assert hass.states.get("switch.extras_dhw_hygiene_enabled").state == "on"
    assert _uid(registry, "number", "dhw_hygiene_temperature") is None
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_CORE_TAKEOVER)
    assert [move["old"] for move in issue_moves(issue.data)] == ["number.extras_dhw_hygiene_temperature"]
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_hold_schedule_program_switch_is_created_and_kept(extras_hass) -> None:
    hass = extras_hass
    forced = feature(
        "heating.circuits.0.operating.programs.forcedLastFromSchedule",
        {"active": {"type": "boolean", "value": False}},
        commands={"activate": {"isExecutable": True, "params": {}},
                  "deactivate": {"isExecutable": False, "params": {}}},
    )
    entry, _, _, registry = await _setup(hass, {}, features=[*_features(), forced])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = _uid(registry, "switch", "circuit_0_hold_schedule_program")
    assert entity_id
    assert hass.states.get(entity_id).state == "off"
    # The registry cleanup on setup must count the switch as provided.
    assert f"{IDENT}-extras-circuit_0_hold_schedule_program" in expected_unique_ids(entry.runtime_data, IDENT)


async def test_core_takes_over_the_hold_switch_of_one_circuit(extras_hass, monkeypatch) -> None:
    """The core has the switch of circuit 1 on its own device: ours goes, and the repair names the new one."""
    hass = extras_hass

    async def core_keys(hass):
        return frozenset({("switch", "extended_heating")})

    monkeypatch.setattr("custom_components.vicare_extras.async_core_keys", core_keys)
    forced = [
        feature(
            f"heating.circuits.{circuit}.operating.programs.forcedLastFromSchedule",
            {"active": {"type": "boolean", "value": False}},
            commands={name: {"isExecutable": True, "params": {}} for name in ("activate", "deactivate")},
        )
        for circuit in (0, 1)
    ]
    entry, _, _, registry = await _setup(hass, {}, [("switch", "extended_heating-1")], [*_features(), *forced])
    for circuit in (0, 1):
        key = f"circuit_{circuit}_hold_schedule_program"
        registry.async_get_or_create(
            "switch", DOMAIN, f"{IDENT}-extras-{key}", config_entry=entry, suggested_object_id=f"extras_{key}"
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _uid(registry, "switch", "circuit_0_hold_schedule_program")
    assert _uid(registry, "switch", "circuit_1_hold_schedule_program") is None
    # Whether the program runs is still shown for both.
    for circuit in (0, 1):
        assert _uid(registry, "binary_sensor", f"circuit_{circuit}_program_forcedLastFromSchedule")
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_CORE_TAKEOVER)
    (move,) = issue_moves(issue.data)
    assert move["old"] == "switch.extras_circuit_1_hold_schedule_program"
    assert move["core"] == registry.async_get_entity_id("switch", "vicare", f"{IDENT}-extended_heating-1")
    assert await hass.config_entries.async_unload(entry.entry_id)


async def _setup_with_power(hass, import_on: bool, moved: bool = True):
    """Set up with yesterday's total array, then let midnight pass.

    A live array moves on by one day; a frozen one (issue #28) only gets a
    new timestamp.
    """
    from homeassistant.util import dt as dt_util

    power = feature(
        "heating.power.consumption.total",
        {"day": {"type": "array", "value": [5.0, 15.2, 17.2], "unit": "kilowattHour"}},
        timestamp=(dt_util.utcnow() - timedelta(days=1)).isoformat(),
    )
    entry, _, _, registry = await _setup(
        hass, {CONF_ALLOW_RAW_COMMANDS: False, CONF_IMPORT_ELECTRICITY: import_on}, features=[*_features(), power]
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    power["properties"]["day"]["value"] = [0.4, 11.1, 15.2] if moved else [5.0, 15.2, 17.2]
    power["timestamp"] = dt_util.utcnow().isoformat()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry, registry


def _previous_day(hass, registry):
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{IDENT}-extras-power_consumption_total_previous_day")
    return hass.states.get(entity_id)


async def _statistic_ids(hass) -> list[str]:
    from pytest_homeassistant_custom_component.components.recorder.common import (
        async_wait_recording_done,
    )

    from homeassistant.components.recorder.statistics import list_statistic_ids

    from custom_components.vicare_extras.statistics_import import statistic_id

    await async_wait_recording_done(hass)
    ids = await hass.async_add_executor_job(list_statistic_ids, hass, {statistic_id(IDENT, "total")})
    return [i["statistic_id"] for i in ids]


async def test_option_imports_electricity_statistics(recorder_mock, extras_hass) -> None:
    from custom_components.vicare_extras.statistics_import import statistic_id

    hass = extras_hass
    entry, registry = await _setup_with_power(hass, True)
    assert await _statistic_ids(hass) == [statistic_id(IDENT, "total")]
    assert _previous_day(hass, registry).state == "11.1"
    # unload removes the listener; a later refresh writes nothing and raises nothing
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_option_off_imports_nothing(recorder_mock, extras_hass) -> None:
    hass = extras_hass
    await _setup_with_power(hass, False)
    assert await _statistic_ids(hass) == []


async def test_frozen_array_is_unknown_and_not_imported(recorder_mock, extras_hass, hass_storage) -> None:
    """Issue #28: the array did not move at midnight, its timestamp did."""
    hass = extras_hass
    entry, registry = await _setup_with_power(hass, True, moved=False)
    assert await _statistic_ids(hass) == []
    state = _previous_day(hass, registry)
    assert state.state == "unknown"
    assert state.attributes["array_check"] == "frozen"
    assert "history" not in state.attributes

    # A reload (or restart) remembers it: saved on unload, read on setup.
    key = f"{DOMAIN}.{entry.entry_id}.arrays"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert any(item["frozen"] for item in hass_storage[key]["data"]["arrays"].values())
    assert _previous_day(hass, registry).attributes["array_check"] == "frozen"
    assert await _statistic_ids(hass) == []

    # Removing the integration removes the saved state.
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


def _consumption(kind: str, circuit: str, values: list[float], ts) -> dict:
    unit = {"gas": "cubicMeter", "power": "kilowattHour"}[kind]
    return feature(
        f"heating.{kind}.consumption.{circuit}",
        {"day": {"type": "array", "value": values, "unit": unit}},
        timestamp=ts.isoformat(),
    )


async def _all_statistic_ids(hass) -> set[str]:
    """Every statistic the integration wrote itself, without those of its sensors."""
    from pytest_homeassistant_custom_component.components.recorder.common import (
        async_wait_recording_done,
    )

    from homeassistant.components.recorder.statistics import list_statistic_ids

    await async_wait_recording_done(hass)
    ids = await hass.async_add_executor_job(list_statistic_ids, hass)
    return {i["statistic_id"] for i in ids if i["source"] == DOMAIN}


async def _pass_midnight(hass, entry, dev, today) -> None:
    """The next fetch, after both arrays moved on by one day."""
    dev.api.service._cache["data"] = [
        *_features(),
        _consumption("power", "total", [0.1, 0.4, 0.3], today),
        _consumption("gas", "total", [0.5, 6.0, 5.5], today),
    ]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_update_from_1_4_6_keeps_electricity_and_adds_no_gas_statistics(
    recorder_mock, extras_hass, hass_storage
) -> None:
    """A gas boiler whose owner already imports its (auxiliary) electricity."""
    from homeassistant.util import dt as dt_util

    from custom_components.vicare_extras.power_check import GAS
    from custom_components.vicare_extras.statistics_import import statistic_id

    hass = extras_hass
    now = dt_util.utcnow()
    yesterday = now - timedelta(days=1)
    before = _consumption("power", "total", [0.4, 0.3, 0.2], yesterday)
    gas = _consumption("gas", "total", [6.0, 5.5, 5.0], yesterday)
    entry, dev, _, registry = await _setup(
        hass,
        {CONF_ALLOW_RAW_COMMANDS: False, CONF_IMPORT_ELECTRICITY: True},
        features=[*_features(), before, gas],
    )
    # What 1.4.6 left behind: the checked electricity array and its entity.
    key = f"{DOMAIN}.{entry.entry_id}.arrays"
    seen = {
        "label": dt_util.as_local(yesterday).date().isoformat(), "values": [0.4, 0.3, 0.2],
        "moved": None, "waiting": False, "frozen": False, "changed_at": None,
    }
    name = f"{IDENT}|heating.power.consumption.total|day"
    hass_storage[key] = {
        "version": 1, "minor_version": 1, "key": key, "data": {"arrays": {name: seen}, "adds_up": []},
    }
    old = registry.async_get_or_create(
        "sensor", DOMAIN, f"{IDENT}-extras-power_consumption_total_previous_day",
        suggested_object_id="my_electricity", config_entry=entry,
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await _pass_midnight(hass, entry, dev, now)
    assert registry.async_get(old.entity_id) is not None
    assert hass.states.get(old.entity_id).state == "0.4"
    gas_state = hass.states.get(_uid(registry, "sensor", "gas_consumption_total_previous_day"))
    assert gas_state.state == "6.0"
    assert gas_state.attributes["unit_of_measurement"] == "m³"
    assert gas_state.attributes["device_class"] == "gas"
    assert await _all_statistic_ids(hass) == {f"vicare_extras:{IDENT}_electricity_total"}

    # Switching the gas import on adds gas; its array has already moved today.
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_IMPORT_GAS: True})
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await _all_statistic_ids(hass) == {
        f"vicare_extras:{IDENT}_electricity_total",
        statistic_id(IDENT, "total", GAS),
    }


async def test_gas_import_alone_writes_no_electricity(recorder_mock, extras_hass) -> None:
    from homeassistant.util import dt as dt_util

    hass = extras_hass
    now = dt_util.utcnow()
    yesterday = now - timedelta(days=1)
    arrays = [
        _consumption("power", "total", [0.4, 0.3, 0.2], yesterday),
        _consumption("gas", "total", [6.0, 5.5, 5.0], yesterday),
    ]
    entry, dev, _, _ = await _setup(hass, {CONF_IMPORT_GAS: True}, features=[*_features(), *arrays])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert await _all_statistic_ids(hass) == set()  # not seen moving on yet
    await _pass_midnight(hass, entry, dev, now)
    assert await _all_statistic_ids(hass) == {f"vicare_extras:{IDENT}_gas_total"}


async def test_room_sensor_status_follows_the_cache(extras_hass) -> None:
    """Issue 90: the status comes with the data the core fetched, whatever its value is."""
    hass = extras_hass
    name = "heating.circuits.0.sensors.temperature.room"

    def room(status: str, **more: dict) -> dict:
        return feature(name, {"status": {"type": "string", "value": status}, **more})

    entry, dev, core, registry = await _setup(
        hass, {}, features=[*_features(), room("connected", value=num(20.5, "celsius"))]
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entity_id = _uid(registry, "sensor", "circuit_0_room_temperature_sensor_status")
    assert entity_id
    registered = registry.async_get(entity_id)
    assert registered.entity_category is EntityCategory.DIAGNOSTIC
    assert registered.disabled_by is None
    state = hass.states.get(entity_id)
    assert state.state == "connected"
    assert state.attributes["feature"] == name
    assert "value" not in state.attributes

    cache = dev.api.service._cache
    for features, expected in (
        ([*_features(), room("notConnected")], "notConnected"),
        ([*_features(), room("somethingNew")], "somethingNew"),
        ([*_features(), feature(name)], "unknown"),
        (_features(), "unavailable"),
        ([*_features(), room("connected")], "connected"),
    ):
        cache["data"] = features
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == expected
    # Read from the cache only: the core was never asked to fetch.
    assert core.refresh_requests == 0
    assert await hass.config_entries.async_unload(entry.entry_id)
