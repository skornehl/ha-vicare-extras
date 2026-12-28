"""Setup retries, migration, reload and device removal (needs the test harness)."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr, issue_registry as ir

from custom_components.vicare_extras import async_remove_config_entry_device
from custom_components.vicare_extras.const import CONF_ALLOW_RAW_COMMANDS, DOMAIN, VICARE_DOMAIN
from custom_components.vicare_extras.coordinator import ISSUE_INTERNALS, ISSUE_OLD_VICARE

from .common import FakeCoreCoordinator, feature, num
from .harness import MockConfigEntry
from .test_init_hass import IDENT, _core_device, _features, _setup, _uid


async def test_retry_while_vicare_is_not_loaded(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {})
    hass.config_entries.async_entries(VICARE_DOMAIN)[0].mock_state(hass, ConfigEntryState.SETUP_RETRY)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.reason == "The ViCare integration is not loaded"


async def test_retry_until_vicare_has_data(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {}, features=[])
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.reason == "The ViCare integration has not fetched any data yet"


@pytest.mark.parametrize(
    "odd",
    [
        *(
            feature("heating.new", {"value": {"type": "number", "value": 5, "unit": unit}})
            for unit in (["celsius"], {"celsius": 1}, 7, None, "")
        ),
        feature("heating.gas.consumption.total", {"day": {"type": "array", "value": [1, 2], "unit": ["cubicMeter"]}}),
        *(
            feature("heating.power.consumption.total", {"day": {"type": "array", "value": [1, 2]}}, timestamp=ts)
            # The last two are out of range in one time zone or the other.
            for ts in (5, "2026-02-30T10:00:00Z", "9999-12-31T23:59:59Z", "0001-01-01T00:00:00Z")
        ),
        feature("heating.circuits.0.operating.programs.forcedLastFromSchedule", commands=5),
        {**feature("heating.new"), "feature": ["heating.new"]},
        {**feature("heating.new"), "feature": None},
        {**feature("heating.new"), "properties": ["value"]},
        {**feature("heating.new"), "properties": 5},
    ],
)
async def test_an_odd_feature_does_not_stop_the_setup(extras_hass, odd) -> None:
    hass = extras_hass
    entry, _, _, registry = await _setup(hass, {}, features=[odd, *_features()])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(_uid(registry, "sensor", "boiler_target_temperature")).state == "50"
    # The report about new data points reads all features too.
    assert entry.runtime_data.datapoints is not None
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_changed_core_internals_raise_a_repair(extras_hass) -> None:
    hass = extras_hass
    entry, dev, _, _ = await _setup(hass, {})
    vicare = hass.config_entries.async_entries(VICARE_DOMAIN)[0]
    vicare.runtime_data = SimpleNamespace()
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.reason.startswith("ViCare Extras cannot read the ViCare integration")
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_INTERNALS)

    # A fixed core: the next attempt loads and drops the repair.
    vicare.runtime_data = SimpleNamespace(devices=[dev])
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_INTERNALS) is None


async def test_back_is_logged_only_after_a_refresh_that_succeeded(extras_hass, caplog) -> None:
    hass = extras_hass
    entry, dev, _, _ = await _setup(hass, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    vicare = hass.config_entries.async_entries(VICARE_DOMAIN)[0]
    back = "ViCare data for 7633_dev_1 is current again"
    with caplog.at_level(logging.INFO, logger="custom_components.vicare_extras.coordinator"):
        dev.api.service._cacheTime = datetime.now() - timedelta(hours=1)
        await coordinator.async_refresh()
        assert "No current ViCare data for 7633_dev_1" in caplog.text

        # Current again, but a second device breaks the refresh: nothing is back yet.
        dev.api.service._cacheTime = datetime.now()
        vicare.runtime_data = SimpleNamespace(devices=[dev, SimpleNamespace()])
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert back not in caplog.text

        vicare.runtime_data = SimpleNamespace(devices=[dev])
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert caplog.text.count(back) == 1
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_migration_keeps_raw_commands_of_old_installations(extras_hass) -> None:
    hass = extras_hass
    await _setup(hass, {})
    old = MockConfigEntry(domain=DOMAIN, options={}, minor_version=1)
    old.add_to_hass(hass)
    assert await hass.config_entries.async_setup(old.entry_id)
    assert old.minor_version == 2
    assert old.options[CONF_ALLOW_RAW_COMMANDS] is True


async def test_newer_entries_are_not_migrated(extras_hass) -> None:
    hass = extras_hass
    hass.config.components.add("vicare")
    newer = MockConfigEntry(domain=DOMAIN, version=2)
    newer.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(newer.entry_id)
    assert newer.state is ConfigEntryState.MIGRATION_ERROR


async def test_changed_options_reload(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, registry = await _setup(hass, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    first = entry.runtime_data
    assert _uid(registry, "sensor", "gas_energy_heating_currentDay") is None
    hass.config_entries.async_update_entry(entry, options={"calorific_value": 11.5})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data is not first
    assert _uid(registry, "sensor", "gas_energy_heating_currentDay")


async def test_reconfigure_reloads_once(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flow = hass.config_entries.flow
    with patch.object(hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload) as reload:
        for reloads in (1, 1):  # the second time nothing changes
            form = await flow.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
            result = await flow.async_configure(form["flow_id"], {"settings_page": False})
            await hass.async_block_till_done()
            assert result["reason"] == "reconfigure_successful"
            assert reload.call_count == reloads
    assert entry.data == {"settings_page": False}
    assert entry.state is ConfigEntryState.LOADED


async def test_reconfigure_loads_an_entry_whose_setup_failed(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {})
    with patch("custom_components.vicare_extras.async_core_keys", side_effect=RuntimeError):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flow = hass.config_entries.flow
    form = await flow.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    await flow.async_configure(form["flow_id"], {"settings_page": False})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_core_update_is_pushed(extras_hass) -> None:
    hass = extras_hass
    entry, dev, core, registry = await _setup(hass, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    dev.api.service._cache["data"].append(
        feature("heating.sensors.temperature.hydraulicSeparator", {"value": num(40, "celsius")})
    )
    for listener in core.listeners:
        listener()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _uid(registry, "sensor", "hydraulic_separator_temperature")


async def test_a_device_the_core_no_longer_reports(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, entities = await _setup(hass, {}, features=_features())
    [vicare] = hass.config_entries.async_entries(VICARE_DOMAIN)
    registry = dr.async_get(hass)
    # The core integration keeps the device, with an entity of its own.
    old_boiler = {(VICARE_DOMAIN, "7633_dev_2")}
    of_core = registry.async_get_or_create(
        config_entry_id=vicare.entry_id, identifiers=old_boiler, name="Old boiler"
    )
    core_entity = entities.async_get_or_create(
        "sensor", VICARE_DOMAIN, "7633_dev_2-outside", config_entry=vicare, device_id=of_core.id
    )
    registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers=old_boiler, name="Old boiler")
    assert len(dr.async_entries_for_config_entry(registry, entry.entry_id)) == 1
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    # Every core entry is loaded, so ViCare Extras leaves the device at startup ...
    [current] = dr.async_entries_for_config_entry(registry, entry.entry_id)
    # ... and takes nothing from the core integration.
    [kept] = dr.async_entries_for_config_entry(registry, vicare.entry_id)
    assert (kept.id, kept.identifiers) == (of_core.id, old_boiler)
    assert entities.async_get(core_entity.entity_id).device_id == of_core.id

    # The user may delete a device that is gone, not one that is there.
    assert (VICARE_DOMAIN, IDENT) in current.identifiers
    assert not await async_remove_config_entry_device(hass, entry, current)
    old = SimpleNamespace(identifiers={(VICARE_DOMAIN, "7633_dev_2")})
    assert await async_remove_config_entry_device(hass, entry, old)

COORDINATOR_LOGGER = "custom_components.vicare_extras.coordinator"


def _device(model: str, features: list[dict], serial: str | None = None) -> SimpleNamespace:
    """A core device; without `serial` like the old ViCare copies (HA <= 2024.6)."""
    dev = _core_device(features, FakeCoreCoordinator())
    dev.config.getModel = lambda: model
    if serial is None:
        del dev.serial
    else:
        dev.serial = serial
    return dev


@pytest.mark.parametrize("gateway_first", [False, True])
async def test_devices_without_serial_keep_the_boiler(extras_hass, caplog, gateway_first) -> None:
    """Issue #36: a Heatbox2 gateway and its boiler share the gateway serial."""
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {})
    boiler = _device("OT_Heating_System_69", _features())
    gateway = _device("Heatbox2", [])
    vicare = hass.config_entries.async_entries(VICARE_DOMAIN)[0]
    vicare.runtime_data = SimpleNamespace(devices=[gateway, boiler] if gateway_first else [boiler, gateway])
    created = Mock(wraps=ir.async_create_issue)
    with (
        patch.object(ir, "async_create_issue", created),
        caplog.at_level(logging.WARNING, logger=COORDINATOR_LOGGER),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        coordinator = entry.runtime_data
        assert list(coordinator.data) == ["7633"]
        assert coordinator.data["7633"].model == "OT Heating System 69"
        assert coordinator.data["7633"].features
        assert coordinator.core_devices["7633"] is boiler

        # Right after a write both caches are empty: writes still go to the boiler.
        boiler.api.service._cache = {}
        await coordinator.async_refresh()
        assert coordinator.core_devices["7633"] is boiler
        assert coordinator.data["7633"].features

    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_OLD_VICARE)
    assert issue is not None
    assert issue.translation_placeholders == {"hidden": "Heatbox2"}
    assert [c.args[2] for c in created.call_args_list].count(ISSUE_OLD_VICARE) == 1
    warnings = [r.getMessage() for r in caplog.records if r.name == COORDINATOR_LOGGER]
    assert len(warnings) == 1
    assert "Showing OT Heating System 69, hiding Heatbox2" in warnings[0]

    # Built-in ViCare integration: each device has its own identifier, the repair goes.
    vicare.runtime_data = SimpleNamespace(
        devices=[_device("Heatbox2", [], "gw-1"), _device("OT_Heating_System_69", _features(), "dev-1")]
    )
    await coordinator.async_refresh()
    assert sorted(coordinator.data) == ["7633_dev_1", "7633_gw_1"]
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_OLD_VICARE) is None


async def test_repair_follows_the_device_left_out(extras_hass) -> None:
    """Both empty at first (another gateway has data), then the boiler gets data."""
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {})
    other = _device("E3_Vitodens_200", _features(), "dev-1")
    gateway = _device("Heatbox2", [])
    boiler = _device("OT_Heating_System_69", [])
    vicare = hass.config_entries.async_entries(VICARE_DOMAIN)[0]
    vicare.runtime_data = SimpleNamespace(devices=[other, gateway, boiler])
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    assert coordinator.core_devices["7633"] is gateway
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_OLD_VICARE)
    assert issue.translation_placeholders == {"hidden": "OT Heating System 69"}

    boiler.api.service._cache = {"data": _features()}
    await coordinator.async_refresh()
    assert coordinator.core_devices["7633"] is boiler
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_OLD_VICARE)
    assert issue.translation_placeholders == {"hidden": "Heatbox2"}


async def test_devices_with_serials_are_kept_apart(extras_hass, caplog) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {})
    boiler = _device("OT_Heating_System_69", _features(), "dev-1")
    gateway = _device("Heatbox2", [], "gw-1")
    hass.config_entries.async_entries(VICARE_DOMAIN)[0].runtime_data = SimpleNamespace(
        devices=[boiler, gateway]
    )
    with caplog.at_level(logging.WARNING, logger=COORDINATOR_LOGGER):
        assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator = entry.runtime_data
    assert coordinator.core_devices == {"7633_dev_1": boiler, "7633_gw_1": gateway}
    assert coordinator.data["7633_dev_1"].features
    assert coordinator.data["7633_gw_1"].features == {}
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_OLD_VICARE) is None
    assert not [r for r in caplog.records if r.name == COORDINATOR_LOGGER]

    assert await hass.config_entries.async_unload(entry.entry_id)
