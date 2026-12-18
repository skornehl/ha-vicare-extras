"""Without a gas tariff nothing changes (needs the test harness).

tests/fixtures/no_tariff.json was written by the release before the tariffs
from the same two polls: every entity with its state and attributes, and
every row of our statistics.
"""

from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
import sys
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import list_statistic_ids
from homeassistant.helpers import entity_registry as er

from custom_components.vicare_extras.const import CONF_IMPORT_ELECTRICITY, CONF_IMPORT_GAS

from .common import feature, num
from .gas_setup import Boiler, add_core_entry, add_extras_entry, consumption, local, rows, settle

BASELINE = Path(__file__).parent / "fixtures" / "no_tariff.json"
TODAY = date(2026, 3, 10)
OPTIONS = {"calorific_value": 11.5, CONF_IMPORT_ELECTRICITY: True, CONF_IMPORT_GAS: True}

# Invented, newest first. The last value is the day before the array starts.
DAYS = {
    "gas.consumption.heating": [2.1, 8.4, 7.9, 9.2, 10.1, 6.6, 7.0, 8.8, 9.9],
    "gas.consumption.dhw": [0.3, 0.9, 1.1, 0.8, 1.2, 1.0, 0.7, 0.9, 1.3],
    "gas.consumption.total": [2.4, 9.3, 9.0, 10.0, 11.3, 7.6, 7.7, 9.7, 11.2],
    "power.consumption.heating": [0.2, 0.6, 0.5, 0.7, 0.8, 0.5, 0.4, 0.6, 0.7],
    "power.consumption.dhw": [0.1, 0.1, 0.2, 0.1, 0.1, 0.2, 0.1, 0.1, 0.1],
    "power.consumption.total": [0.3, 0.7, 0.7, 0.8, 0.9, 0.7, 0.5, 0.7, 0.8],
}
MONTHS = [70.0, 230.0, 260.0, 240.0, 180.0, 90.0, 40.0, 15.0, 14.0, 20.0, 50.0, 120.0, 190.0]
YEARS = [560.0, 1400.0]


def _features(now, yesterday: bool) -> list[dict[str, Any]]:
    out = []
    for name, values in DAYS.items():
        unit = "cubicMeter" if name.startswith("gas") else "kilowattHour"
        share = {"heating": 0.8, "dhw": 0.2, "total": 1.0}[name.rsplit(".", 1)[1]]
        days = values[1:9] if yesterday else values[:8]
        out.append(
            consumption(
                f"heating.{name}", now, days,
                [round(v * share, 2) for v in MONTHS], [round(v * share, 2) for v in YEARS], unit,
            )
        )
    for circuit in ("heating", "dhw"):
        out.append(
            feature(
                f"heating.gas.consumption.summary.{circuit}",
                {
                    p: num(v, "cubicMeter")
                    for p, v in (("currentDay", 2.1), ("currentMonth", 61.5), ("lastMonth", 184.0),
                                 ("currentYear", 448.0), ("lastYear", 1120.0))
                },
            )
        )
    out.append(feature("heating.boiler.temperature", {"value": num(50, "celsius")}))
    return out


async def _snapshot(hass, entry) -> dict[str, Any]:
    entities = {}
    for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        state = hass.states.get(item.entity_id)
        entities[item.unique_id] = {
            "entity_id": item.entity_id,
            "disabled": item.disabled_by is not None,
            "state": state and state.state,
            "attributes": state and {k: v for k, v in sorted(state.attributes.items()) if k != "friendly_name"},
        }
    ids = await get_instance(hass).async_add_executor_job(list_statistic_ids, hass)
    statistics = {}
    for item in sorted(ids, key=lambda i: i["statistic_id"]):
        sid = item["statistic_id"]
        if sid.startswith("vicare_extras:"):
            statistics[sid] = {
                "name": item["name"],
                "unit": item["statistics_unit_of_measurement"],
                "rows": [[r["start"], r["state"], r["sum"]] for r in await rows(hass, sid)],
            }
    return json.loads(json.dumps({"entities": dict(sorted(entities.items())), "statistics": statistics}, default=str))


async def _two_days(hass, freezer):
    """Set up the evening before, then poll again on the next day."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    boiler = Boiler()
    evening = local(TODAY - timedelta(days=1), 20)
    freezer.move_to(evening)
    boiler.report(_features(evening, yesterday=True), evening)
    add_core_entry(hass, boiler)
    entry = add_extras_entry(hass, OPTIONS)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await settle(hass)
    noon = local(TODAY)
    freezer.move_to(noon)
    boiler.report(_features(noon, yesterday=False), noon)
    await entry.runtime_data.async_refresh()
    await settle(hass)
    return entry


async def test_nothing_changes_without_a_tariff(
    recorder_mock, extras_hass, hass_storage, freezer, monkeypatch
) -> None:
    hass = extras_hass
    # Put back afterwards: the tests of the tracker patch the module they imported.
    monkeypatch.delitem(sys.modules, "custom_components.vicare_extras.cost_tracker", raising=False)
    entry = await _two_days(hass, freezer)
    result = await _snapshot(hass, entry)
    expected = json.loads(BASELINE.read_text())
    assert result["statistics"] == expected["statistics"]
    assert result["entities"].keys() == expected["entities"].keys()
    assert result == expected
    assert len(expected["statistics"]) == 6

    assert not [key for key in hass_storage if key.endswith("_diary")]
    assert "custom_components.vicare_extras.cost_tracker" not in sys.modules
    assert await hass.config_entries.async_unload(entry.entry_id)
    await settle(hass)
    assert not [key for key in hass_storage if key.endswith("_diary")]
