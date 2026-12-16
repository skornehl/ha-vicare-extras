"""What 1.6.0 stored and wrote for gas stays exactly as it is (needs the test harness).

tests/fixtures/gas_1_6_0.json was written by 1.6.0 from _history() below: its
stored files, every row of our statistics, every cost sensor, the diagnostics
and the answers of the actions. The numbers are invented.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticData, StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import async_add_external_statistics, get_metadata
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.const import CONF_IMPORT_GAS, DOMAIN
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics

from .gas_setup import (
    IDENT,
    House,
    add_core_sensor,
    add_extras_entry,
    add_gas_statistic,
    local,
    rows,
    settle,
    tariff,
)
from .test_gas_tracker_hass import (  # noqa: F401 - fixtures
    DIARY,
    TODAY,
    Setup,
    _gas,
    _quiet_database,
    setup,
    writes,
)

BASELINE = Path(__file__).parent / "fixtures" / "gas_1_6_0.json"
STORED = (DIARY, "vicare_extras.extras_entry.arrays")
# A boiler, one with a fuel cell that came in July, an old one in kWh that came in
# October, and one with nothing but the summary. What the core missed of the old one
# is more than 5 %, but less than a step of 1 kWh a day.
HOUSES = (
    (House(_gas), "cubicMeter", False),
    (House(_gas, date(2025, 7, 10), circuits=("heating", "dhw", "total"), extra=2.0), "cubicMeter", False),
    (House(lambda day: (12.0, 10.0), date(2025, 10, 3)), "kilowattHour", False),
    (House(lambda day: (4.0, 1.5)), "cubicMeter", True),
)
IDENTS = tuple(IDENT.replace("_1", f"_{n}") for n in (1, 2, 3, 4))
PARTS = ("cost_heating", "cost_dhw", "cost_total", "heating", "dhw", "total")
SIDS = tuple(f"{DOMAIN}:{ident}_gas_{part}" for ident in IDENTS for part in PARTS)
LAST = TODAY + timedelta(days=3)
RENAMED = "sensor.fuel_cell_last_month"


def _entity(hass, ident: str, key: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{ident}-extras-{key}")
    assert entity_id is not None
    return entity_id


def _tariffs() -> list[dict[str, Any]]:
    bill = {"kwh": 8000.0, "from": "2024-12-20", "to": "2025-06-30", "factor": 10.2}
    billed = tariff("2025-01-01", 0.09, standing=146.0)
    del billed["data"]["calorific_value"]
    return [
        tariff("2022-01-01", 0.07, 10.4, 120.0),
        {**billed, "data": billed["data"] | {"bill": bill}},
        tariff("2025-11-16", 0.14, 10.6, 182.5),
    ]


def _report(setup: Setup, now: datetime, stuck: bool = False) -> None:
    """All three devices at `now`; with `stuck` the first one still has the lists of the day before."""
    setup.move_to(now)
    for number, (house, unit, summary) in enumerate(HOUSES):
        features = house.features(now, unit, summary)
        if stuck and number == 0:
            for old, new in zip(house.features(now - timedelta(days=1), unit), features, strict=True):
                new["properties"] = old["properties"]
        setup.boiler.report(features, now, number)


async def _poll(setup: Setup, now: datetime, stuck: bool = False) -> None:
    _report(setup, now, stuck)
    await setup.poll(now, report=False)


def _add_costs(hass, ident: str, first: date, values: dict[str, float]) -> None:
    """Costs a lost diary left in the recorder."""
    for part, value in values.items():
        data = [
            StatisticData(start=local(first + timedelta(days=i), 0), state=value, sum=round(value * (i + 1), 4))
            for i in range(3)
        ]
        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE, has_sum=True, name="E3 Vitodens 200 gas cost (daily, Viessmann)",
            source=DOMAIN, statistic_id=f"{DOMAIN}:{ident}_gas_{part}", unit_class=None, unit_of_measurement="EUR",
        )
        async_add_external_statistics(hass, metadata, data)


async def _history(setup: Setup) -> list[Any]:
    """Four days with everything a diary can hold; the answers of the actions."""
    hass = setup.hass
    core = {
        0: ("gas_consumption_heating_today", "hotwater_gas_consumption_today"),
        1: (None, None, "gas_consumption_total_today"),
        2: ("gas_consumption_heating_today", "hotwater_gas_consumption_today"),
        3: ("gas_summary_consumption_heating_currentday", "hotwater_gas_summary_consumption_heating_currentday"),
    }
    for number, unit, first in (
        (0, "m³", date(2025, 8, 20)), (1, "m³", date(2025, 8, 1)), (2, "kWh", date(2025, 10, 5)),
        (3, "m³", date(2025, 11, 10)),
    ):
        for circuit, key in enumerate(core[number]):
            if key is None:
                continue
            counter = HOUSES[number][0].counter(first, date(2025, 12, 8), circuit, 0.93)
            if number == 0:
                # Two jumps of the counter: these days are rejected.
                for day, jump in ((date(2025, 9, 14), 400.0), (date(2025, 9, 20), -400.0)):
                    counter = {
                        start: (state, total + jump if start >= local(day, 0) else total)
                        for start, (state, total) in counter.items()
                    }
            # One entity per device, whatever their names.
            add_core_sensor(hass, setup.vicare, key, counter, unit, IDENTS[number])
    add_gas_statistic(
        hass, f"{DOMAIN}:{IDENT}_gas_heating", {date(2025, 8, 1) + timedelta(days=i): 2.9 for i in range(12)}
    )
    _add_costs(hass, IDENT, date(2022, 3, 1), {"cost_heating": 1.5, "cost_dhw": 0.5, "cost_total": 2.3})
    await settle(hass)

    _report(setup, local(TODAY - timedelta(days=1), 20))
    setup.entry = add_extras_entry(hass, {CONF_IMPORT_GAS: True}, subentries_data=_tariffs())
    assert await hass.config_entries.async_setup(setup.entry.entry_id)
    await settle(hass)
    await _poll(setup, local(TODAY))
    # Renamed by the user.
    registry = er.async_get(hass)
    registry.async_update_entity(_entity(hass, IDENTS[1], "gas_cost_previous_month"), new_entity_id=RENAMED)

    device = er.async_get(hass).async_get(
        er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{IDENT}-extras-gas_cost_previous_day")
    ).device_id
    answers = []
    for action, data in (
        ("import_gas_months", {"dry_run": False, "months": [
            {"month": f"2024-{month:02d}", "heating": 95.5, "hot_water": 29.25} for month in range(1, 9)
        ] + [{"month": "2025-10", "heating": 40.0}]}),
        ("remove_imported_gas_months", {"first_month": "2024-07", "last_month": "2024-12"}),
    ):
        if action == "remove_imported_gas_months":
            # Days the diary knows nothing of, for example from a restored database.
            add_gas_statistic(
                hass, f"{DOMAIN}:{IDENT}_gas_heating", {date(2021, 5, 1): 2.5, date(2021, 5, 2): 2.6}
            )
        answers.append(
            await hass.services.async_call(
                DOMAIN, action, {**data, "device_id": device}, blocking=True, return_response=True
            )
        )
        await settle(hass)
    await _poll(setup, local(TODAY + timedelta(days=1), 13))
    await setup.change_tariff("2025-11-16", price=0.15)
    await _poll(setup, local(TODAY + timedelta(days=2), 14), stuck=True)
    await _poll(setup, local(LAST, 15))
    return answers


METADATA = ("has_sum", "name", "source", "unit_class", "unit_of_measurement")


async def _statistics(hass) -> dict[str, Any]:
    """Metadata and rows; "days" has [state, sum] of days in a row under the first one."""
    known = await get_instance(hass).async_add_executor_job(lambda: get_metadata(hass, statistic_ids=set(SIDS)))
    out = {}
    for sid in SIDS:
        if sid not in known:
            continue
        days: dict[str, list[Any]] = {}
        following = None
        for row in await rows(hass, sid):
            # Every row starts at midnight.
            assert row["start"] == local(row["day"], 0).timestamp()
            if row["day"] != following:
                run = days[row["day"].isoformat()] = []
            run.append([row["state"], row["sum"]])
            following = row["day"] + timedelta(days=1)
        out[sid] = {"metadata": {key: known[sid][1][key] for key in METADATA}, "days": days}
    return out


def _add_statistics(hass, statistics: dict[str, Any]) -> None:
    """Put back what _statistics() read."""
    for sid, statistic in statistics.items():
        data = [
            StatisticData(start=local(date.fromisoformat(first) + timedelta(days=i), 0), state=state, sum=total)
            for first, run in statistic["days"].items()
            for i, (state, total) in enumerate(run)
        ]
        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE, statistic_id=sid, **statistic["metadata"]
        )
        async_add_external_statistics(hass, metadata, data)


async def _sensors(setup: Setup) -> dict[str, Any]:
    registry = er.async_get(setup.hass)
    return {
        item.unique_id: {
            "entity_id": item.entity_id,
            "state": setup.hass.states.get(item.entity_id).state,
            "attributes": dict(setup.hass.states.get(item.entity_id).attributes),
        }
        for item in er.async_entries_for_config_entry(registry, setup.entry.entry_id)
        if "gas_cost" in item.unique_id
    }


async def _diagnostics(setup: Setup) -> list[Any]:
    devices = (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"]
    return [device["gas_costs"] for device in devices]


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


async def test_gas_works_as_in_1_6_0(setup, hass_storage) -> None:  # noqa: F811
    setup.boiler.devices += type(setup.boiler)(len(HOUSES)).devices[1:]
    answers = await _history(setup)
    result = {
        "answers": answers,
        "sensors": await _sensors(setup),
        "statistics": await _statistics(setup.hass),
        "diagnostics": await _diagnostics(setup),
        "options": dict(setup.entry.options),
        "subentries": [
            {
                "subentry_id": subentry.subentry_id, "subentry_type": subentry.subentry_type,
                "unique_id": subentry.unique_id, "title": subentry.title, "data": dict(subentry.data),
            }
            for subentry in setup.entry.subentries.values()
        ],
    }
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(setup.hass)
    result["stored"] = {key: hass_storage[key] for key in STORED}
    expected = json.loads(BASELINE.read_text())
    result = _plain(result)
    assert result.keys() == expected.keys()
    for key, value in expected.items():
        assert result[key] == value, key


async def test_start_with_what_1_6_0_stored(setup, hass_storage, writes) -> None:  # noqa: F811
    """The diary is read and saved as it was, the sensors are the same, and no row is written again."""
    hass, before = setup.hass, json.loads(BASELINE.read_text())
    setup.boiler.devices += type(setup.boiler)(len(HOUSES)).devices[1:]
    hass_storage.update(json.loads(json.dumps(before["stored"])))
    _add_statistics(hass, before["statistics"])
    await settle(hass)
    _report(setup, local(LAST, 15))
    setup.entry = add_extras_entry(hass, before["options"], subentries_data=before["subentries"])
    # The entities as 1.6.0 left them, one renamed: a cost sensor that is not
    # there in time would be removed, and come back with its old name.
    registry = er.async_get(hass)
    for unique_id, sensor in before["sensors"].items():
        registry.async_get_or_create(
            "sensor", DOMAIN, unique_id, config_entry=setup.entry,
            suggested_object_id=sensor["entity_id"].removeprefix("sensor."),
        )
    assert await hass.config_entries.async_setup(setup.entry.entry_id)
    await settle(hass)
    await _poll(setup, local(LAST, 15) + timedelta(minutes=5))
    assert _plain(await _sensors(setup)) == before["sensors"]
    assert writes == []
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    assert await _statistics(hass) == before["statistics"]
    assert _plain(hass_storage[DIARY]) == before["stored"][DIARY]

