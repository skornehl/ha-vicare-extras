"""After the update from 1.8.0, gas and a gas boiler's auxiliary power stay as they were (needs the test harness).

tests/fixtures/gas_1_8_0.json was written by 1.8.0 itself from the history of
test_upgrade_hass.py, with one change: the first boiler also reports its
auxiliary power, and the daily electricity goes into the statistics too. It
has no electricity tariff, so the update must add nothing: no entity, no
statistic and no file. The numbers are invented.

To record it again, run this file with RECORD_1_8_0=1 against the code of the
tag v1.8.0.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import list_statistic_ids
from homeassistant.helpers import entity_registry as er

from custom_components.vicare_extras.const import CONF_IMPORT_ELECTRICITY, CONF_IMPORT_GAS, DOMAIN

from . import test_upgrade_hass as upgrade
from .gas_setup import House, add_extras_entry, settle
from .test_gas_tracker_hass import DIARY, Setup, _quiet_database, setup, writes  # noqa: F401 - fixtures

BASELINE = Path(__file__).parent / "fixtures" / "gas_1_8_0.json"
POWER = House(lambda day: (0.4, 0.15), circuits=("heating", "dhw", "total"), prefix="heating.power.consumption.")


class _WithPower(House):
    """A gas boiler that reports its auxiliary power as well."""

    def __init__(self, gas: House) -> None:
        self.__dict__.update(gas.__dict__)

    def features(self, now: datetime, unit: str = "cubicMeter", summary: bool = False) -> list[dict[str, Any]]:
        return [*super().features(now, unit, summary), *POWER.features(now, "kilowattHour", summary)]


async def _entities(setup: Setup) -> dict[str, Any]:
    """Every entity of ViCare Extras with its state, as Home Assistant shows them."""
    registry = er.async_get(setup.hass)
    out = {}
    for item in er.async_entries_for_config_entry(registry, setup.entry.entry_id):
        state = setup.hass.states.get(item.entity_id)
        out[item.unique_id] = {
            "entity_id": item.entity_id,
            "disabled": item.disabled_by is not None,
            "state": state.state if state else None,
            "attributes": {k: v for k, v in state.attributes.items() if k != "friendly_name"} if state else None,
        }
    return out


async def _statistic_ids(hass) -> list[str]:
    found = await get_instance(hass).async_add_executor_job(list_statistic_ids, hass)
    return sorted(item["statistic_id"] for item in found if item["statistic_id"].startswith(f"{DOMAIN}:"))


async def test_update_from_1_8_0(setup, hass_storage, monkeypatch) -> None:  # noqa: F811
    houses = list(upgrade.HOUSES)
    houses[0] = (_WithPower(houses[0][0]), *houses[0][1:])
    monkeypatch.setattr(upgrade, "HOUSES", tuple(houses))
    options = {CONF_IMPORT_GAS: True, CONF_IMPORT_ELECTRICITY: True}
    real_add = add_extras_entry
    monkeypatch.setattr(upgrade, "add_extras_entry", lambda hass, _options, **kw: real_add(hass, options, **kw))
    setup.boiler.devices += type(setup.boiler)(len(houses)).devices[1:]
    # A month of gas that never closed, from long ago: 1.8.0 keeps it and its days.
    diary = f"{DOMAIN}.extras_entry.gas_diary"
    circuit = {
        "days": {}, "months": {}, "years": {}, "imported": {}, "rejected": {}, "running_day": None,
        "running_months": {"2024-06": [50.0, "2024-06-20"]}, "last_running": None,
    }
    device = {
        "model": "E3 Vitodens 200", "unit": "m³", "uses_total": False, "recorder_read": None,
        "last_seen": "2024-06-20", "circuits": {"heating": circuit}, "kept": {}, "removed": {},
    }
    hass_storage[diary] = {
        "version": 1, "minor_version": 1, "key": diary, "data": {"devices": {upgrade.IDENT: device}, "factors": {}},
    }
    answers = await upgrade._history(setup)
    electricity = [sid.replace("_gas_", "_electricity_") for sid in upgrade.SIDS]
    monkeypatch.setattr(upgrade, "SIDS", (*upgrade.SIDS, *electricity))
    result = {
        "answers": answers,
        "entities": await _entities(setup),
        "statistic_ids": await _statistic_ids(setup.hass),
        "statistics": await upgrade._statistics(setup.hass),
        "gas_diagnostics": await upgrade._diagnostics(setup),
    }
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(setup.hass)
    result["stored"] = {key: hass_storage[key] for key in sorted(hass_storage) if key.startswith(f"{DOMAIN}.")}
    result = upgrade._plain(result)
    if os.environ.get("RECORD_1_8_0"):
        BASELINE.write_text(json.dumps(result, sort_keys=True) + "\n")
    expected = json.loads(BASELINE.read_text())
    assert result.keys() == expected.keys()
    for key, value in expected.items():
        assert result[key] == value, key
    # The boiler reports electricity, but without a tariff there are no electricity costs.
    assert not [key for key in result["stored"] if "electricity" in key]
    gas = result["stored"][diary]["data"]["devices"][upgrade.IDENT]["circuits"]["heating"]
    assert gas["running_months"]["2024-06"] == [50.0, "2024-06-20"]
    assert not [sid for sid in result["statistic_ids"] if "electricity_cost" in sid]
    assert f"{DOMAIN}:{upgrade.IDENT}_electricity_total" in result["statistic_ids"]
