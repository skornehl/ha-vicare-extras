"""After the update from 1.9.0, the electricity costs of a fixed tariff stay as they were (needs the test harness).

tests/fixtures/electricity_1_9_0.json was written by 1.9.0 itself from
_history() below: a heat pump with two electricity tariffs, the "today"
sensors of the core, lists that stop for two days and a price that is
corrected. It holds every entity, every row of our statistics, the
diagnostics and the stored files. The numbers are invented.

Whatever comes later for other installations (a price from a sensor, a meter
of the heat pump) must add nothing here: no attribute, no statistic, no file,
and the config entry stays what 1.9.0 can load.

To record it again, run this file with RECORD_1_9_0=1 against the code of the
tag v1.9.0.
"""

from __future__ import annotations

from datetime import date, timedelta
import json
import os
from pathlib import Path
from typing import Any

from homeassistant.helpers import entity_registry as er

from custom_components.vicare_extras.const import CONF_IMPORT_ELECTRICITY, DOMAIN
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics

from . import test_upgrade_hass as upgrade
from .gas_setup import IDENT, add_extras_entry, local, settle
from .test_electricity_costs_hass import (  # noqa: F401 - fixtures
    COSTS,
    TARIFFS,
    USED,
    HeatPump,
    _core,
    setup,
)
from .test_gas_tracker_hass import TODAY, _quiet_database, writes  # noqa: F401 - fixtures
from .test_upgrade_1_8_0_hass import _entities, _statistic_ids

BASELINE = Path(__file__).parent / "fixtures" / "electricity_1_9_0.json"
SIDS = (*COSTS, *USED)
OPTIONS = {CONF_IMPORT_ELECTRICITY: True}
LAST = TODAY + timedelta(days=4)
RENAMED = "sensor.heat_pump_power_last_month"


async def _history(setup: HeatPump) -> None:  # noqa: F811
    """Five days: a start with what the core recorded, two days of stopped lists, a corrected price."""
    hass = setup.hass
    _core(setup, date(2025, 10, 31), date(2025, 12, 8), 0.97)
    await setup.start(*TARIFFS, options=OPTIONS)
    # Renamed by the user.
    registry = er.async_get(hass)
    previous_month = registry.async_get_entity_id("sensor", DOMAIN, f"{IDENT}-extras-electricity_cost_previous_month")
    assert previous_month is not None
    registry.async_update_entity(previous_month, new_entity_id=RENAMED)
    await setup.poll(local(TODAY + timedelta(days=1), 13))
    stopped = local(TODAY + timedelta(days=1), 13)
    setup.stopped = {"heating": stopped, "total": stopped}
    setup.summaries = {"heating": 0.0}
    for days in (2, 3):
        await setup.poll(local(TODAY + timedelta(days=days), 12 + days))
    setup.stopped, setup.summaries = {}, {}
    subentry = setup.entry.subentries["power_2025-11-16"]
    hass.config_entries.async_update_subentry(setup.entry, subentry, data={**subentry.data, "price": 0.27})
    await settle(hass)
    await setup.poll(local(LAST, 16))


async def _diagnostics(setup: HeatPump) -> list[Any]:  # noqa: F811
    devices = (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"]
    return [device["electricity_costs"] for device in devices]


def _entry(setup: HeatPump) -> dict[str, Any]:  # noqa: F811
    """The config entry as it is stored."""
    entry = setup.entry
    return {
        "version": entry.version,
        "minor_version": entry.minor_version,
        "data": dict(entry.data),
        "options": dict(entry.options),
        "subentries": [
            {
                "subentry_id": subentry.subentry_id, "subentry_type": subentry.subentry_type,
                "unique_id": subentry.unique_id, "title": subentry.title, "data": dict(subentry.data),
            }
            for subentry in entry.subentries.values()
        ],
    }


def _stored(hass_storage) -> dict[str, Any]:
    return {key: hass_storage[key] for key in sorted(hass_storage) if key.startswith(f"{DOMAIN}.")}


def _costs(entities: dict[str, Any]) -> dict[str, Any]:
    return {unique_id: entity for unique_id, entity in entities.items() if "electricity_cost" in unique_id}


async def test_electricity_works_as_in_1_9_0(setup, hass_storage, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(upgrade, "SIDS", SIDS)
    await _history(setup)
    result = {
        "entities": await _entities(setup),
        "statistic_ids": await _statistic_ids(setup.hass),
        "statistics": await upgrade._statistics(setup.hass),
        "diagnostics": await _diagnostics(setup),
        "entry": _entry(setup),
    }
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(setup.hass)
    result["stored"] = _stored(hass_storage)
    result = upgrade._plain(result)
    if os.environ.get("RECORD_1_9_0"):
        BASELINE.write_text(json.dumps(result, sort_keys=True) + "\n", "utf-8")
    expected = json.loads(BASELINE.read_text("utf-8"))
    assert result.keys() == expected.keys()
    for key, value in expected.items():
        assert result[key] == value, key
    # What the history is there for: days from the core, estimated days and both prices.
    assert result["entry"]["minor_version"] == 2
    assert sorted(result["stored"]) == [f"{DOMAIN}.extras_entry.arrays", f"{DOMAIN}.extras_entry.electricity_diary"]
    assert sorted(result["statistic_ids"]) == sorted(SIDS)
    month = result["entities"][f"{IDENT}-extras-electricity_cost_current_month"]
    assert month["attributes"]["estimated_days"] > 0
    assert result["entities"][f"{IDENT}-extras-electricity_cost_previous_month"]["entity_id"] == RENAMED


async def test_start_with_what_1_9_0_stored(setup, hass_storage, writes, monkeypatch) -> None:  # noqa: F811
    """Everything is read and saved as it was: the same sensors, no row written again, no new file."""
    hass, before = setup.hass, json.loads(BASELINE.read_text("utf-8"))
    monkeypatch.setattr(upgrade, "SIDS", SIDS)
    hass_storage.update(json.loads(json.dumps(before["stored"])))
    _core(setup, date(2025, 10, 31), date(2025, 12, 8), 0.97)
    upgrade._add_statistics(hass, before["statistics"])
    await settle(hass)
    setup.report(local(LAST, 16))
    stored = before["entry"]
    setup.entry = add_extras_entry(hass, stored["options"], data=stored["data"], subentries_data=stored["subentries"])
    # The entities as 1.9.0 left them, one renamed.
    registry = er.async_get(hass)
    for unique_id, entity in before["entities"].items():
        domain, object_id = entity["entity_id"].split(".", 1)
        registry.async_get_or_create(
            domain, DOMAIN, unique_id, config_entry=setup.entry, suggested_object_id=object_id
        )
    assert await hass.config_entries.async_setup(setup.entry.entry_id)
    await settle(hass)
    await setup.poll(local(LAST, 16) + timedelta(minutes=5))

    entities = upgrade._plain(await _entities(setup))
    assert entities.keys() == before["entities"].keys()
    assert _costs(entities) == _costs(before["entities"])
    assert {unique_id: entity["entity_id"] for unique_id, entity in entities.items()} == {
        unique_id: entity["entity_id"] for unique_id, entity in before["entities"].items()
    }
    assert writes == []
    assert upgrade._plain(await _diagnostics(setup)) == before["diagnostics"]
    assert upgrade._plain(_entry(setup)) == stored
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    assert await _statistic_ids(hass) == before["statistic_ids"]
    assert await upgrade._statistics(hass) == before["statistics"]
    after = upgrade._plain(_stored(hass_storage))
    assert after.keys() == before["stored"].keys()
    diary = f"{DOMAIN}.extras_entry.electricity_diary"
    assert after[diary] == before["stored"][diary]
