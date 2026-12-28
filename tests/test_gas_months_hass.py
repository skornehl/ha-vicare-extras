"""Entering old gas months, and our gas statistic from the diary (needs the test harness).

The numbers are invented, see test_gas_tracker_hass.py: 1 m³ costs 1.00 and
the meter 1.00 a day. The lists reach back to December 2024.
"""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
import json
import threading
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError, Unauthorized
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras import cost_tracker, statistics_import
from custom_components.vicare_extras.const import CONF_IMPORT_GAS, DOMAIN
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics
from custom_components.vicare_extras.costs import month_days
from custom_components.vicare_extras.cost_tracker import CostTracker

from .gas_setup import (
    IDENT,
    House,
    add_core_sensor,
    add_gas_statistic,
    changes,
    local,
    rows,
    settle,
    tariff,
)
from .test_gas_tracker_hass import (  # noqa: F401 - fixtures
    COSTS,
    DIARY,
    HEATING,
    HOT_WATER,
    TODAY,
    TOTAL,
    Setup,
    _core,
    _gas,
    _nothing,
    _quiet_database,
    setup,
    writes,
)

GAS_HEATING = f"vicare_extras:{IDENT}_gas_heating"
GAS_HOT_WATER = f"vicare_extras:{IDENT}_gas_dhw"
GAS_TOTAL = f"vicare_extras:{IDENT}_gas_total"
GAS = (GAS_HEATING, GAS_HOT_WATER, GAS_TOTAL)
IMPORT = {CONF_IMPORT_GAS: True}
OLD = [
    {"month": "2021-08", "heating": 0.0, "hot_water": 31.0},
    {"month": "2021-09", "heating": 30.0, "hot_water": 30.0},
    {"month": "2024-02", "heating": 116.0, "hot_water": 29.0},
]


async def _act(setup: Setup, action: str, **data: Any) -> dict[str, Any]:
    answer = await setup.hass.services.async_call(DOMAIN, action, data, blocking=True, return_response=True)
    await settle(setup.hass)
    return answer


async def _enter(setup: Setup, months: list[dict[str, Any]] = OLD, dry_run: bool = False, **kw: Any) -> dict[str, Any]:
    return await _act(setup, "import_gas_months", months=months, dry_run=dry_run, **kw)


async def _all(hass, sids: tuple[str, ...]) -> dict[str, dict[str, float]]:
    return {sid: await changes(hass, sid) for sid in sids}


# --------------------------------------------------------------------- only checking


async def test_check_is_the_default_and_leaves_no_trace(setup, writes, hass_storage) -> None:
    hass = setup.hass
    await setup.start(options=IMPORT)
    before = await _all(hass, GAS)
    with patch.object(hass.config_entries, "async_reload") as reload:
        answer = await _act(setup, "import_gas_months", months=OLD)
    assert not reload.called
    assert answer["dry_run"] is True
    assert (answer["unit"], answer["writes_gas_statistic"], answer["differences"]) == ("m³", True, [])
    assert [m["month"] for m in answer["months"]] == ["2021-08", "2021-09", "2024-02"]
    assert answer["months"][2]["heating"]["use"] == "whole_month"
    assert setup.entry.runtime_data.gas is None
    # Not later either, when a delayed save would be due.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=2))
    await settle(hass)
    assert DIARY not in hass_storage
    assert writes == []
    assert await _all(hass, GAS) == before


async def test_check_shows_a_table_that_slipped_by_a_month(setup) -> None:
    """April and May 2025 have the heating of the month after; Viessmann's list shows it."""
    setup.house = House(lambda day: ({4: 4.0, 5: 2.0, 6: 0.0, 7: 0.0}.get(day.month, 5.0), 1.0))
    _core(setup, date(2025, 3, 31), date(2025, 12, 8))
    await setup.start()
    right = [{"month": "2025-04", "heating": 120.0}, {"month": "2025-05", "heating": 62.0}]
    assert (await _enter(setup, right, dry_run=True))["differences"] == []
    slipped = [{"month": "2025-04", "heating": 62.0}, {"month": "2025-05", "heating": 0.0}]
    differences = (await _enter(setup, slipped, dry_run=True))["differences"]
    assert [(d["month"], d["circuit"], d["difference"]) for d in differences] == [
        ("2025-04", "heating", -58.0), ("2025-05", "heating", -62.0)
    ]


async def test_check_compares_whole_years(setup) -> None:
    """Viessmann still has the year 2024, but only its December."""
    await setup.start()
    months = [{"month": f"2024-{m:02d}", "heating": 90.0, "hot_water": 30.0} for m in range(1, 12)]
    year, = (await _enter(setup, months, dry_run=True))["years"]
    # Really 366 days with 3 m³ and 1 m³; December comes from the list.
    assert year["year"] == "2024"
    assert year["heating"] == {
        "total": 11 * 90.0 + 93, "missing_days": 0, "viessmann": 1098.0, "difference": 11 * 90.0 + 93 - 1098
    }
    half, = (await _enter(setup, months[:6], dry_run=True))["years"]
    assert half["heating"]["missing_days"] == 366 - 31 - sum((31, 29, 31, 30, 31, 30))
    # Nothing to compare with, and no total for the running year.
    older = await _enter(setup, [OLD[0], {"month": "2025-11", "heating": 120.0}], dry_run=True)
    assert [(y["year"], y["hot_water"]["total"], y["hot_water"]["viessmann"]) for y in older["years"]] == [
        ("2021", 31.0, None)
    ]


# ------------------------------------------------------------------------- entering


async def test_enter_months_without_a_tariff(setup, writes, monkeypatch, hass_storage) -> None:
    """The diary begins with them, and from then on writes our gas statistic alone, today included."""
    hass = setup.hass
    await setup.start(options=IMPORT)
    before = await _all(hass, GAS)
    assert max(before[GAS_HEATING]) == "2025-12-09"
    second_writer = []
    monkeypatch.setattr(
        statistics_import, "async_add_external_statistics", lambda hass, meta, rows: second_writer.append(meta)
    )
    answer = await _enter(setup)
    assert answer["dry_run"] is False
    assert hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["imported"] == {
        "2021-08": 0.0, "2021-09": 30.0, "2024-02": 116.0
    }
    months = {sid: await changes(hass, sid, "month") for sid in GAS}
    assert {m: months[GAS_HEATING][m] for m in ("2021-08-01", "2021-09-01", "2024-02-01", "2025-11-01")} == {
        "2021-08-01": 0.0, "2021-09-01": 30.0, "2024-02-01": 116.0, "2025-11-01": 120.0
    }
    assert months[GAS_TOTAL]["2024-02-01"] == 145.0
    assert "2023-01-01" not in months[GAS_TOTAL]  # not entered, not invented
    daily = await changes(hass, GAS_TOTAL)
    assert (daily["2024-02-29"], daily["2025-12-09"], daily["2025-12-10"]) == (5.0, 6.0, 0.6)
    for sid in (GAS_HEATING, GAS_HOT_WATER):
        daily = await changes(hass, sid)
        assert {day: daily[day] for day in before[sid]} == before[sid]
    # No costs, no cost sensors without a tariff
    assert {sid for _, sid, _ in writes} == set(GAS)
    assert setup.entry.runtime_data.gas.periods[IDENT].month == {}
    await setup.poll(local(TODAY, 13, 5))
    assert second_writer == []
    assert (await changes(hass, GAS_TOTAL))["2025-12-10"] > 0.6


async def test_costs_of_entered_months(setup) -> None:
    """A tariff change on 8 February 2024; only the month is known, and it is a leap year."""
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), tariff("2024-02-08", price=0.12, factor=11.0, standing=732.0))
    answer = await _enter(setup)
    assert answer["writes_gas_statistic"] is False
    assert await rows(hass, GAS_TOTAL) == []
    daily = await changes(hass, TOTAL)
    assert daily["2021-08-31"] == 2.0
    assert daily["2024-02-07"] == pytest.approx(5 + 365 / 366, abs=1e-3)
    assert daily["2024-02-08"] == pytest.approx(5 * 11 * 0.12 + 2, abs=1e-3)
    month = (await changes(hass, TOTAL, "month"))["2024-02-01"]
    assert month == pytest.approx(7 * (5 + 365 / 366) + 22 * (5 * 11 * 0.12 + 2), abs=1e-3)
    assert (await changes(hass, HEATING, "month"))["2021-09-01"] == 30.0
    sums = [row["sum"] for row in await rows(hass, TOTAL)]
    assert sums == sorted(sums)


async def test_entering_a_month_again_replaces_it(setup, writes) -> None:
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    await _enter(setup)
    writes.clear()
    await _enter(setup, [{"month": "2021-09", "heating": 60.0}])
    assert (await changes(hass, GAS_HEATING, "month"))["2021-09-01"] == 60.0
    assert (await changes(hass, GAS_HOT_WATER, "month"))["2021-09-01"] == 30.0  # not given, not changed
    assert (await changes(hass, HEATING, "month"))["2021-09-01"] == 60.0
    assert "clear" not in {what for what, _, _ in writes}


async def test_month_with_only_one_circuit(setup) -> None:
    """No total for it: half of the gas would look like all of it."""
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    await _enter(setup, [{"month": "2022-03", "heating": 93.0}])
    assert (await changes(hass, GAS_HEATING, "month"))["2022-03-01"] == 93.0
    assert "2022-03-01" not in await changes(hass, GAS_HOT_WATER, "month")
    assert "2022-03-01" not in await changes(hass, GAS_TOTAL, "month")


async def test_gas_statistic_switched_on_later(setup) -> None:
    hass = setup.hass
    await setup.start(tariff("2025-11-16"))
    await _enter(setup)
    assert await rows(hass, GAS_HEATING) == []
    hass.config_entries.async_update_entry(setup.entry, options=IMPORT)
    await settle(hass)
    assert (await changes(hass, GAS_HEATING, "month"))["2021-09-01"] == 30.0


@pytest.mark.parametrize("hot_water", [0.0, 31.0])
async def test_hot_water_entered_for_a_device_that_only_heats(setup, hot_water) -> None:
    """From a time it made hot water too, or just a column of zeros: later days are not missing anything."""
    hass = setup.hass
    setup.house = House(lambda day: (5.0, 0.0), circuits=("heating",))
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    await _enter(setup, [{"month": "2021-08", "heating": 62.0, "hot_water": hot_water}])
    assert (await changes(hass, GAS_TOTAL, "month"))["2021-08-01"] == 62.0 + hot_water
    assert (await changes(hass, TOTAL, "month"))["2021-08-01"] == 62.0 + hot_water + 31
    assert setup.state("gas_cost_previous_month").attributes["missing_days"] == 0
    assert setup.state("gas_cost_previous_year").attributes["missing_days"] == 0
    await setup.poll(local(TODAY + timedelta(days=1), 13))
    daily = await changes(hass, GAS_TOTAL)
    assert (daily["2025-12-09"], daily["2025-12-10"]) == (5.0, 5.0)
    assert setup.entry.runtime_data.gas.diary.devices[IDENT].kept == {}


async def test_months_before_the_boiler_was_connected(setup) -> None:
    """Viessmann's list has them too, as 0. Only where a month is entered that 0 does not count."""
    hass = setup.hass
    setup.house = House(_gas, built=date(2025, 9, 10))
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    answer = await _enter(setup, [{"month": "2025-03", "heating": 93.0, "hot_water": 31.0}])
    assert answer["months"][0]["heating"]["use"] == "whole_month"
    assert answer["differences"] == []
    months = await changes(hass, GAS_TOTAL, "month")
    assert (months["2025-03-01"], months["2025-04-01"], months["2025-10-01"]) == (124.0, 0.0, 124.0)
    assert (await changes(hass, HEATING, "month"))["2025-03-01"] == 93.0


async def test_only_the_heating_of_the_month_it_was_connected(setup) -> None:
    """The heating counts as entered. Hot water keeps what Viessmann has since then."""
    setup.house = House(_gas, built=date(2025, 9, 10))
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    before = await changes(setup.hass, HOT_WATER, "month")
    assert before["2025-09-01"] == 21.0
    answer = await _enter(setup, [{"month": "2025-09", "heating": 90.0}])
    assert answer["months"][0]["heating"]["use"] == "whole_month"
    assert (await changes(setup.hass, HEATING, "month"))["2025-09-01"] == 90.0
    assert await changes(setup.hass, HOT_WATER, "month") == before
    assert (await changes(setup.hass, GAS_TOTAL, "month"))["2025-09-01"] == 111.0


async def test_new_boiler_that_has_not_burned_anything_yet(setup) -> None:
    """Changed in summer: its list has only zeros, all from before, and the old boiler's months are entered."""
    hass = setup.hass
    setup.house = House(_gas, built=date(2026, 1, 1))
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    answer = await _enter(setup, [{"month": "2025-03", "heating": 93.0, "hot_water": 31.0}])
    assert answer["months"][0]["heating"]["use"] == "whole_month"
    months = await changes(hass, GAS_TOTAL, "month")
    assert (months["2025-03-01"], months["2025-04-01"]) == (124.0, 0.0)
    assert (await changes(hass, HEATING, "month"))["2025-03-01"] == 93.0


async def test_nothing_is_entered_in_another_unit(setup, hass_storage) -> None:
    """The device changed from m³ to kWh; the diary is still in m³."""
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    setup.unit = "kilowattHour"
    await setup.poll(local(TODAY, 13, 5))
    before = await _all(hass, GAS + COSTS)
    for dry_run in (True, False):
        with pytest.raises(ServiceValidationError) as error:
            await _enter(setup, dry_run=dry_run)
        assert error.value.translation_key == "gas_unit_changed"
        assert error.value.translation_placeholders == {"unit": "m³"}
    assert setup.entry.runtime_data.gas.diary.devices[IDENT].entered_months() == set()
    assert await _all(hass, GAS + COSTS) == before


async def test_summer_without_heating_is_known(setup) -> None:
    """That 0 of Viessmann is a value: the boiler was there before and after."""
    setup.house = House(lambda day: (0.0 if day.month in (6, 7, 8) else 5.0, 1.0))
    await setup.start()
    month, = (await _enter(setup, [{"month": "2025-07", "heating": 40.0}], dry_run=True))["months"]
    assert (month["heating"]["use"], month["heating"]["viessmann"], month["heating"]["differs"]) == (
        "not_needed", 0.0, True
    )


async def test_list_that_is_reset_after_a_month_was_entered(setup) -> None:
    hass = setup.hass
    await setup.start(options=IMPORT)
    await _enter(setup)
    now = local(TODAY, 13, 5)
    features = setup.house.features(now)
    for feat in features:
        month = feat["properties"]["month"]["value"]
        # 23 months as another device might list them, all empty
        feat["properties"]["month"]["value"] = [month[0], *[0.0] * 23]
    setup.boiler.report(features, now)
    await setup.poll(now, report=False)
    assert (await changes(hass, GAS_HEATING, "month"))["2024-02-01"] == 116.0
    assert (await changes(hass, GAS_HEATING, "month"))["2025-11-01"] == 120.0


async def test_fuel_cell(setup) -> None:
    """It burns 2 m³ a day on top; entered months only have heating and hot water."""
    hass = setup.hass
    setup.house = House(_gas, circuits=("heating", "dhw", "total"), extra=2.0)
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    await _enter(setup)
    months = await changes(hass, GAS_TOTAL, "month")
    assert (months["2024-02-01"], months["2025-11-01"]) == (145.0, 210.0)
    assert (await changes(hass, GAS_TOTAL))["2025-12-09"] == 8.0


async def test_poll_without_the_heating_features(setup) -> None:
    """For a moment only the total is there: entered months do not turn into days nobody can remove."""
    hass = setup.hass
    setup.house = House(_gas, circuits=("heating", "dhw", "total"))
    await setup.start(options=IMPORT)
    before = await _all(hass, GAS)
    await _enter(setup)
    now = local(TODAY, 13, 5)
    setup.boiler.report([f for f in setup.house.features(now) if f["feature"].endswith("total")], now)
    await setup.poll(now, report=False)
    assert setup.entry.runtime_data.gas.diary.devices[IDENT].uses_total
    await setup.poll(local(TODAY, 14))
    await _act(setup, "remove_imported_gas_months")
    after = await _all(hass, GAS)
    for sid in GAS:
        assert {day for day in after[sid] if day < "2024-12"} == {day for day in before[sid] if day < "2024-12"}


async def test_entered_zero_next_to_a_little_measured_gas(setup) -> None:
    """August without heating, but the sensor of the core once saw 0.1 m³."""
    hass = setup.hass
    setup.house = House(lambda day: (0.1 if day.day == 10 else 0.0, 1.0))
    _core(setup, date(2024, 8, 8), date(2024, 8, 12))
    await setup.start(options=IMPORT)
    await _enter(setup, [{"month": "2024-08", "heating": 0.0, "hot_water": 31.0}])
    heating = await changes(hass, GAS_HEATING)
    assert len([day for day in heating if day.startswith("2024-08")]) == 31
    assert (heating["2024-08-10"], heating["2024-08-20"]) == (0.1, 0.0)


async def test_time_zone_moved_west(setup) -> None:
    """The old rows start on the evening before; their days are not counted twice."""
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    await _enter(setup)
    before = await _all(hass, GAS + COSTS)
    await setup.crash()
    await hass.config.async_set_time_zone("Europe/London")
    await setup.restart()
    await setup.poll(local(TODAY, 12, 5))
    after = await _all(hass, GAS + COSTS)
    for sid in GAS + COSTS:
        assert {day: gas for day, gas in after[sid].items() if day < "2025-12-10"} == {
            day: gas for day, gas in before[sid].items() if day < "2025-12-10"
        }
    assert setup.entry.runtime_data.gas.diary.devices[IDENT].kept == {}


# ------------------------------------------------------------------- at the same time


async def test_two_imports_at_once(setup, hass_storage) -> None:
    """Without a diary both would start from nothing, and the last one would win."""
    await setup.start(options=IMPORT)
    await asyncio.gather(_enter(setup, OLD[:1]), _enter(setup, OLD[1:]), _enter(setup, OLD[2:], dry_run=True))
    imported = hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["imported"]
    assert list(imported) == ["2021-08", "2021-09", "2024-02"]


@pytest.mark.parametrize("diary", [False, True])
@pytest.mark.parametrize("action", ["import_gas_months", "remove_imported_gas_months"])
async def test_tariff_changed_while_an_action_waits(setup, hass_storage, diary, action) -> None:
    """The entry is reloaded meanwhile. The action says so instead of reporting a success that is gone."""
    hass = setup.hass
    await setup.start(options=IMPORT)
    if diary:
        await _enter(setup, OLD[:1])
    elif action != "import_gas_months":
        pytest.skip("nothing to take out")
    release = threading.Event()
    # The recorder is busy, so the action waits; the tracker has begun a pass, so removing waits as well.
    get_instance(hass).async_clear_statistics([], on_done=lambda: release.wait(10))
    setup.report(local(TODAY, 12, 30))
    await setup.entry.runtime_data.async_refresh()
    data = {"months": OLD, "dry_run": False} if action == "import_gas_months" else {}
    call = hass.async_create_task(
        hass.services.async_call(DOMAIN, action, data, blocking=True, return_response=True)
    )
    for _ in range(10):
        await asyncio.sleep(0)
    assert not call.done()
    setup.add_tariff("2021-08-01")
    for _ in range(20):
        await hass.async_add_executor_job(threading.Event().wait, 0.005)
    release.set()
    with pytest.raises(HomeAssistantError) as error:
        await call
    assert error.value.translation_key == "gas_entry_reloaded"
    await settle(hass)
    assert setup.entry.state is ConfigEntryState.LOADED
    # Once more, and it is there to stay.
    if action == "import_gas_months":
        await _enter(setup)
        expected = ["2021-08", "2021-09", "2024-02"]
    else:
        assert (await _act(setup, action))["removed"] == OLD[:1]
        expected = []
    await setup.crash()
    await setup.restart()
    imported = setup.entry.runtime_data.gas.diary.devices[IDENT].circuits["heating"].imported
    assert list(imported) == expected


async def test_replaced_tracker_saves_nothing_any_more(setup, hass_storage) -> None:
    """An action that waited through a reload must not write the diary of before over the new one."""
    hass = setup.hass
    await setup.start(tariff("2025-11-16"), options=IMPORT)
    old = setup.entry.runtime_data.gas
    await _enter(setup)
    assert setup.entry.runtime_data.gas is not old
    setup.report(local(TODAY + timedelta(days=1), 13))  # something to save
    data = setup.entry.runtime_data.data
    with patch.object(old._store, "async_save") as save, patch.object(old._store, "async_delay_save") as later:
        for dry_run in (True, False):
            with pytest.raises(cost_tracker.TrackerStopped):
                await old.async_import_months(data, IDENT, {"2022-01": {"heating": 1.0}}, dry_run)
        with pytest.raises(cost_tracker.TrackerStopped):
            await old.async_remove_months(IDENT, None, None)
    assert not save.called and not later.called
    await settle(hass)
    imported = hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["imported"]
    assert list(imported) == ["2021-08", "2021-09", "2024-02"]


async def test_device_in_kwh(setup) -> None:
    setup.house = House(lambda day: (50.0, 10.0))
    setup.unit = "kilowattHour"
    await setup.start(options=IMPORT)
    assert (await _enter(setup, [{"month": "2021-09", "heating": 300.0, "hot_water": 60.0}]))["unit"] == "kWh"
    assert (await changes(setup.hass, GAS_TOTAL, "month"))["2021-09-01"] == 360.0


# --------------------------------------------------------------------- taking them out


async def test_remove_months_again(setup, writes, hass_storage) -> None:
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    before = await _all(hass, GAS + COSTS)
    await _enter(setup)
    assert await _all(hass, GAS + COSTS) != before
    answer = await _act(setup, "remove_imported_gas_months", first_month="2021-09")
    assert answer == {"removed": OLD[1:]}
    assert min((await changes(hass, GAS_TOTAL))) == "2021-08-01"
    answer = await _act(setup, "remove_imported_gas_months")
    assert answer == {"removed": OLD[:1]}
    assert await _all(hass, GAS + COSTS) == before
    assert await _act(setup, "remove_imported_gas_months") == {"removed": []}
    # Two passes later the recorder is tidy, and nothing is written any more.
    await setup.poll(local(TODAY, 12, 1))
    writes.clear()
    await setup.poll(local(TODAY, 12, 2))
    assert writes == []
    assert setup.entry.runtime_data.gas.diary.devices[IDENT].removed == {}


async def test_remove_without_a_diary(setup) -> None:
    await setup.start(options=IMPORT)
    assert await _act(setup, "remove_imported_gas_months", last_month="2022-01") == {"removed": []}


@pytest.mark.parametrize("lost", ["write", "both"])
async def test_stopped_while_months_are_taken_out(setup, monkeypatch, lost) -> None:
    """The power goes after the clearing, or before it: the next start finishes it."""
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    before = await _all(hass, GAS + COSTS)
    await _enter(setup)
    with monkeypatch.context() as broken, patch.object(CostTracker, "async_stop", _nothing):
        broken.setattr(cost_tracker, "async_add_external_statistics", lambda *args: None)
        if lost == "both":
            broken.setattr(Recorder, "async_clear_statistics", lambda self, sids, **kw: None)
        await _act(setup, "remove_imported_gas_months")
        await setup.crash()
    await setup.restart()
    assert await _all(hass, GAS + COSTS) == before


# ---------------------------------------------------- days only our statistic knows


async def test_days_only_the_gas_statistic_has_are_kept(setup, hass_storage, writes) -> None:
    """Total only, from a time the circuits were not trusted: no diary knows them."""
    hass = setup.hass
    old = {date(2023, 5, 1) + timedelta(days=i): 2.0 + i for i in range(5)}
    add_gas_statistic(hass, GAS_TOTAL, old)
    await settle(hass)
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    expected = {day.isoformat(): value for day, value in old.items()}

    async def _kept() -> bool:
        daily = await changes(hass, GAS_TOTAL)
        return {day: gas for day, gas in daily.items() if day < "2024"} == expected

    assert await _kept()
    await _enter(setup, [{"month": "2024-02", "heating": 116.0, "hot_water": 29.0}])
    assert (await changes(hass, GAS_TOTAL, "month"))["2024-02-01"] == 145.0
    # Taking the month out clears the statistic; the old days are in the diary by then.
    days = hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["total"]["days"]
    assert days == {day: [value, "own", True] for day, value in expected.items()}
    writes.clear()
    await _act(setup, "remove_imported_gas_months")
    assert ("clear", GAS_TOTAL, 0) in writes
    assert await _kept()
    assert "2024-02-01" not in await changes(hass, GAS_TOTAL, "month")
    sums = [row["sum"] for row in await rows(hass, GAS_TOTAL)]
    assert sums == sorted(sums)


async def test_lost_diary_comes_back_from_the_gas_statistic(setup, hass_storage) -> None:
    """Entered months too: they then count as days, as docs/gas-costs.md says."""
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    await _enter(setup)
    before = await _all(hass, GAS + COSTS)
    await setup.crash()
    del hass_storage[DIARY]
    await setup.restart()
    assert await _all(hass, GAS + COSTS) == before
    assert await _act(setup, "remove_imported_gas_months") == {"removed": []}


async def test_days_an_older_diary_does_not_know_are_taken_over(setup, hass_storage) -> None:
    """Rows from after the diary was saved, as with an old backup."""
    hass = setup.hass
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    await _enter(setup)
    await setup.crash()
    add_gas_statistic(hass, GAS_TOTAL, {date(2023, 5, 1): 7.0})
    await settle(hass)
    await setup.restart()
    assert hass_storage[DIARY]["data"]["devices"][IDENT]["kept"] == {}
    await setup.poll(local(TODAY, 12, 1))
    assert (await changes(hass, GAS_TOTAL))["2023-05-01"] == 7.0
    await _act(setup, "remove_imported_gas_months")
    assert (await changes(hass, GAS_TOTAL))["2023-05-01"] == 7.0
    assert hass_storage[DIARY]["data"]["devices"][IDENT]["kept"] == {"gas_total": {"2023-05-01": 7.0}}


@pytest.mark.parametrize("entered", [True, False])
async def test_measured_totals_beat_an_estimate(setup, entered) -> None:
    """The total was measured on days on which the heating list was not trusted.

    Neither an entered month nor the first tariff may replace them with the
    same gas spread evenly, and taking the month out leaves them.
    """
    hass = setup.hass
    july = {date(2025, 7, d): 2.0 if d % 2 else 6.0 for d in range(1, 32)}
    add_gas_statistic(hass, GAS_TOTAL, july)
    add_gas_statistic(hass, GAS_HOT_WATER, {day: 1.0 for day in july})
    await settle(hass)
    # Viessmann's list gives July 93 m³ of heating: 3 m³ for each day.
    await setup.start(*(() if entered else (tariff("2025-01-01"),)), options=IMPORT)
    if entered:
        await _enter(setup, [{"month": "2024-07", "heating": 0.0, "hot_water": 31.0}])
    daily = await changes(hass, GAS_TOTAL)
    assert {date.fromisoformat(day): gas for day, gas in daily.items() if day[:7] == "2025-07"} == july
    if entered:
        assert daily["2024-07-10"] == 1.0
        await _act(setup, "remove_imported_gas_months")
        daily = await changes(hass, GAS_TOTAL)
        assert {date.fromisoformat(day): gas for day, gas in daily.items() if day[:7] == "2025-07"} == july
        assert "2024-07-10" not in daily


async def test_totals_of_an_entered_month_come_back(setup) -> None:
    """Hot water and total were measured in July 2024, heating was not; then July is entered and taken out."""
    hass = setup.hass
    july = {date(2024, 7, d): 1.0 + d / 10 for d in range(1, 32)}
    for sid in (GAS_TOTAL, GAS_HOT_WATER):
        add_gas_statistic(hass, sid, july)
    await settle(hass)
    await setup.start(options=IMPORT)
    before = (await changes(hass, GAS_TOTAL), await changes(hass, GAS_HOT_WATER))
    await _enter(setup, [{"month": "2024-07", "heating": 0.0}])
    assert (await changes(hass, GAS_HEATING, "month"))["2024-07-01"] == 0.0
    await _act(setup, "remove_imported_gas_months")
    after = (await changes(hass, GAS_TOTAL), await changes(hass, GAS_HOT_WATER))
    for old, new in zip(before, after, strict=True):
        assert {day: gas for day, gas in new.items() if day < "2024-08"} == {
            day: gas for day, gas in old.items() if day < "2024-08"
        }


async def test_lost_diary_of_a_device_that_only_heats(setup, hass_storage) -> None:
    """Hot water then comes back as days of our statistic. The device still has none to miss."""
    hass = setup.hass
    setup.house = House(lambda day: (5.0, 0.0), circuits=("heating",))
    await setup.start(tariff("2021-08-01"), options=IMPORT)
    await _enter(setup, [{"month": "2021-08", "heating": 22.5, "hot_water": 10.0}])
    before = await _all(hass, GAS)
    await setup.crash()
    del hass_storage[DIARY]
    await setup.restart()
    after = await _all(hass, GAS)
    for sid in GAS:
        assert after[sid] == pytest.approx(before[sid], abs=2e-4)
    # 22.5 m³ on 31 days; rounding each day must not add up.
    assert (await changes(hass, GAS_HEATING, "month"))["2021-08-01"] == pytest.approx(22.5, abs=1e-3)
    await setup.poll(local(TODAY + timedelta(days=1), 13))
    assert (await changes(hass, GAS_TOTAL))["2025-12-10"] == 5.0
    assert setup.state("gas_cost_previous_day").attributes["missing_days"] == 0


async def test_gas_statistic_in_another_unit_is_left_alone(setup, caplog) -> None:
    hass = setup.hass
    add_gas_statistic(hass, GAS_HEATING, {date(2023, 5, 1): 50.0}, "kWh")
    await settle(hass)
    await setup.start(tariff("2025-11-16"), options=IMPORT)
    assert len(await rows(hass, GAS_HEATING)) == 1
    assert len(await rows(hass, GAS_HOT_WATER)) > 300
    assert caplog.text.count("it is stored in kWh, but the device now reports m³") == 1


# --------------------------------------------------------------------------- refused


@pytest.mark.parametrize(
    ("months", "key"),
    [
        ([{"month": "2025-12", "heating": 1.0}], "gas_month_not_closed"),
        ([{"month": "2026-01", "heating": 1.0}], "gas_month_not_closed"),
        ([OLD[0], OLD[1], {"month": "2021-08", "heating": 5.0}], "gas_month_twice"),
    ],
)
async def test_months_that_cannot_be_entered(setup, hass_storage, months, key) -> None:
    await setup.start(options=IMPORT)
    with pytest.raises(ServiceValidationError) as error:
        await _enter(setup, months)
    assert error.value.translation_key == key
    assert DIARY not in hass_storage


@pytest.mark.parametrize(
    "month",
    [
        {"month": "2021-13", "heating": 1.0},
        {"month": "08.2021", "heating": 1.0},
        {"month": "2021-08"},
        {"month": "2021-08", "heating": -1.0},
        {"month": "2021-08", "heating": "nan"},
        {"month": "2021-08", "heating": "inf"},
        {"month": "2021-08", "heating": 1.0, "total": 2.0},
    ],
)
async def test_malformed_months(setup, month) -> None:
    from voluptuous import Invalid  # noqa: PLC0415

    await setup.start()
    with pytest.raises(Invalid):
        await _enter(setup, [month])


async def test_only_for_administrators(setup, hass_read_only_user) -> None:
    await setup.start()
    for action, data in (("import_gas_months", {"months": OLD}), ("remove_imported_gas_months", {})):
        with pytest.raises(Unauthorized):
            await setup.hass.services.async_call(
                DOMAIN, action, data, blocking=True, context=Context(user_id=hass_read_only_user.id)
            )


async def test_unreadable_diary(setup, hass_storage, writes, monkeypatch) -> None:
    """Nobody writes our gas statistic then, and nothing can be entered."""
    hass = setup.hass
    second_writer = []
    await setup.start(options=IMPORT)
    await _enter(setup)
    await setup.crash()
    hass_storage[DIARY]["data"]["devices"][IDENT]["unit"] = "?"
    damaged = json.dumps(hass_storage[DIARY])
    monkeypatch.setattr(
        statistics_import, "async_add_external_statistics", lambda hass, meta, rows: second_writer.append(meta)
    )
    writes.clear()
    await setup.restart()
    await setup.poll(local(TODAY + timedelta(days=1), 13))
    assert setup.entry.state is ConfigEntryState.LOADED
    for action, data in (("import_gas_months", {"months": OLD}), ("remove_imported_gas_months", {})):
        with pytest.raises(ServiceValidationError) as error:
            await _act(setup, action, **data)
        assert error.value.translation_key == "gas_diary_unreadable"
    assert (writes, second_writer) == ([], [])
    assert json.dumps(hass_storage[DIARY]) == damaged


async def test_diagnostics_count_the_months_only(setup) -> None:
    await setup.start(options=IMPORT)
    await _enter(setup, [{"month": "2021-09", "heating": 123.456, "hot_water": 65.432}])
    costs = (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"][0]["gas_costs"]
    assert costs["circuits"]["heating"]["imported_months"] == 1
    assert (costs["writes_gas_statistic"], costs["kept_gas_days"], costs["tariffs"]) == (True, 0, 0)
    text = json.dumps(costs, default=str)
    assert "123.4" not in text and "65.4" not in text


# --------------------------------------------------------------- one long way through


async def test_many_months_then_days_and_many_tariffs(setup, writes) -> None:
    """Months from March 2024 on, days of the core since 12 February 2025 with a gap
    and a jump back a year later, eleven tariffs, some from the middle of a month.
    Everything is compared with a calculation of its own."""
    hass = setup.hass
    today = date(2026, 12, 10)

    def _burned(day: date) -> tuple[float, float]:
        winter = {1: 9.0, 2: 8.0, 3: 6.0, 4: 3.0, 5: 1.0, 9: 1.0, 10: 3.0, 11: 6.0, 12: 8.0}.get(day.month, 0.0)
        return winter, 1.0 + day.year % 3 / 2

    setup.house = House(_burned, circuits=("heating", "dhw", "total"))
    first_month, first_day = date(2024, 3, 1), date(2025, 2, 12)
    gap = (date(2026, 2, 3), date(2026, 2, 20))
    for circuit, key in enumerate(("gas_consumption_heating_today", "hotwater_gas_consumption_today")):
        before = setup.house.counter(first_day, gap[0] - timedelta(days=1), circuit)
        after = setup.house.counter(gap[1], today - timedelta(days=2), circuit)
        add_core_sensor(hass, setup.vicare, key, before | after)

    # Months first, as a check and then for good ...
    def _month(label: str) -> dict[str, Any]:
        first, last = month_days(label)
        days = [_burned(first + timedelta(days=i)) for i in range((last - first).days + 1)]
        return {"month": label, "heating": sum(d[0] for d in days), "hot_water": sum(d[1] for d in days)}

    labels = [*(f"2024-{m:02d}" for m in range(3, 13)), "2025-01", "2025-02"]
    months = [_month(label) for label in labels]
    await setup.start(today=today, options=IMPORT)
    answer = await _enter(setup, months, dry_run=True)
    assert (len(answer["months"]), answer["differences"]) == (12, [])
    assert {m["heating"]["use"] for m in answer["months"][:-1]} == {"whole_month"}
    assert answer["months"][-1]["heating"]["use"] == "missing_days"
    await _enter(setup, months)

    # ... then one tariff after the other.
    tariffs = [
        ("2024-01-01", 0.05, 10.0, 100.0), ("2024-04-08", 0.10, 10.0, 110.0), ("2024-06-01", 0.20, 10.1, 120.0),
        ("2024-09-01", 0.18, 10.1, 130.0), ("2024-12-15", 0.16, 10.2, 140.0), ("2025-01-01", 0.14, 10.2, 150.0),
        ("2025-02-20", 0.17, 10.3, 160.0), ("2025-06-01", 0.13, 10.3, 170.0), ("2025-10-01", 0.09, 10.4, 180.0),
        ("2026-01-01", 0.08, 10.4, 190.0), ("2026-05-01", 0.07, 10.5, 200.0),
    ]
    for number, (valid_from, price, factor, standing) in enumerate(tariffs):
        setup.add_tariff(valid_from, price=price, factor=factor, standing=standing)
        if number == 0:
            await settle(hass)  # the others follow before its first pass is done
        await asyncio.sleep(0)
    await settle(hass)

    def _expected() -> tuple[dict[str, float], dict[str, float]]:
        gas: dict[str, float] = {}
        cost: dict[str, float] = {}
        day = first_month
        while day < date(2026, 12, 1):
            _, price, factor, standing = [t for t in tariffs if t[0] <= day.isoformat()][-1]
            used = sum(_burned(day))
            label = f"{day.isoformat()[:7]}-01"
            gas[label] = gas.get(label, 0.0) + used
            cost[label] = cost.get(label, 0.0) + used * factor * price + standing / (366 if day.year == 2024 else 365)
            day += timedelta(days=1)
        return gas, cost

    async def _check() -> None:
        gas, cost = _expected()
        for sid, expected in ((GAS_TOTAL, gas), (TOTAL, cost)):
            got = await changes(hass, sid, "month")
            got.pop("2026-12-01")
            assert got == pytest.approx(expected, abs=2e-3), sid
            sums = [row["sum"] for row in await rows(hass, sid)]
            assert sums == sorted(sums)
            assert len(sums) == (today - first_month).days + 1

    await _check()
    assert setup.state("gas_cost_previous_year").attributes["missing_days"] == 0

    # One month out, and in again.
    removed = (await _act(setup, "remove_imported_gas_months", first_month="2024-07", last_month="2024-07"))["removed"]
    assert removed == [_month("2024-07")]
    assert "2024-07-01" not in await changes(hass, GAS_TOTAL, "month")
    assert "2024-07-01" not in await changes(hass, TOTAL, "month")
    await _enter(setup, removed)
    await _check()
    # And at rest nothing is written any more.
    await setup.poll(local(today, 12, 5))
    writes.clear()
    await setup.poll(local(today, 12, 10))
    assert writes == []
