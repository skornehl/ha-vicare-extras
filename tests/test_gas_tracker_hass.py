"""Gas diary, cost statistics and cost sensors against a real recorder (needs the test harness).

The numbers are invented. The house burns 3 m³ a day for heating until
15 November 2025 and 5 m³ after, and 1 m³ for hot water. One m³ is 10 kWh and
one kWh costs 0.10: every m³ costs 1.00, and the meter 1.00 a day.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import json
import logging
import threading
from types import MappingProxyType, SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.components.recorder import Recorder, get_instance
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    list_statistic_ids,
)
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras import cost_tracker
from custom_components.vicare_extras.const import CONF_IMPORT_GAS, CONF_SEASON_START
from custom_components.vicare_extras.cost_sensors import period_label
from custom_components.vicare_extras.cost_tracker import CostTracker
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics

from .common import feature, num
from .gas_setup import (
    IDENT,
    Boiler,
    House,
    add_core_entry,
    add_core_sensor,
    add_extras_entry,
    add_gas_statistic,
    changes,
    entity_id,
    local,
    rows,
    settle,
    tariff,
)

TODAY = date(2025, 12, 10)
HEATING = f"vicare_extras:{IDENT}_gas_cost_heating"
HOT_WATER = f"vicare_extras:{IDENT}_gas_cost_dhw"
TOTAL = f"vicare_extras:{IDENT}_gas_cost_total"
COSTS = (HEATING, HOT_WATER, TOTAL)
DIARY = "vicare_extras.extras_entry.gas_diary"


def _gas(day: date) -> tuple[float, float]:
    return (3.0 if day < date(2025, 11, 16) else 5.0), 1.0


HOUSE = House(_gas)


class Setup:
    """One installation through starts, polls and crashes."""

    def __init__(self, hass, freezer, house: House = HOUSE, boilers: int = 1) -> None:
        self.hass = hass
        self.freezer = freezer
        self.house = house
        self.boiler = Boiler(boilers)
        self.vicare = add_core_entry(hass, self.boiler)
        self.entry: Any = None
        self.unit = "cubicMeter"
        self._moves = 0

    def move_to(self, now: datetime) -> None:
        """Set the clock, each time a little later than asked for.

        After a round step, like exactly 5 minutes, a timer of the recorder can
        be due a fraction of a microsecond later. The stopped clock never gets
        there, and the event loop waits for it without pause.
        """
        self._moves += 1
        self.freezer.move_to(now + timedelta(seconds=1.37 * self._moves))

    def report(self, now: datetime, device: int = 0) -> None:
        self.move_to(now)
        self.boiler.report(self.house.features(now, self.unit), now, device)

    async def start(self, *tariffs: dict, today: date = TODAY, options: dict | None = None) -> None:
        """Set up the evening before, then poll at noon: only then the day list is trusted."""
        await settle(self.hass)  # what the core recorded is in the database
        self.report(local(today - timedelta(days=1), 20))
        self.entry = add_extras_entry(self.hass, options, subentries_data=list(tariffs))
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await settle(self.hass)
        await self.poll(local(today))

    async def poll(self, now: datetime, report: bool = True) -> None:
        if report:
            self.report(now)
        else:
            self.move_to(now)
        await self.entry.runtime_data.async_refresh()
        await settle(self.hass)

    async def crash(self) -> None:
        """Stop without saving anything, like a power cut."""
        with patch.object(CostTracker, "async_stop", _nothing):
            assert await self.hass.config_entries.async_unload(self.entry.entry_id)
        await settle(self.hass)

    async def restart(self) -> None:
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await settle(self.hass)

    def state(self, key: str):
        return self.hass.states.get(entity_id(self.hass, key))

    def add_tariff(self, valid_from: str, **kw: Any) -> None:
        new = tariff(valid_from, **kw)
        self.hass.config_entries.async_add_subentry(
            self.entry, ConfigSubentry(**{**new, "data": MappingProxyType(new["data"])})
        )

    async def change_tariff(self, valid_from: str, **data: Any) -> None:
        subentry = self.entry.subentries[f"tariff_{valid_from}"]
        self.hass.config_entries.async_update_subentry(self.entry, subentry, data={**subentry.data, **data})
        await settle(self.hass)

    async def delete_tariff(self, valid_from: str) -> None:
        self.hass.config_entries.async_remove_subentry(self.entry, f"tariff_{valid_from}")
        await settle(self.hass)


async def _nothing(self) -> None:
    return None


@pytest.fixture(autouse=True)
def _quiet_database():
    """A year of days is a lot of SQL; logging each statement takes most of the time."""
    logger = logging.getLogger("sqlalchemy.engine")
    level = logger.level
    logger.setLevel(logging.WARNING)
    yield
    logger.setLevel(level)


@pytest.fixture
async def setup(recorder_mock, extras_hass, hass_storage, freezer):
    await extras_hass.config.async_set_time_zone("Europe/Berlin")
    extras_hass.config.currency = "EUR"
    freezer.move_to(local(TODAY))
    return Setup(extras_hass, freezer)


@pytest.fixture
def writes(monkeypatch) -> list[tuple[str, str, int]]:
    """Every change of a statistic: (what, statistic, rows)."""
    calls: list[tuple[str, str, int]] = []
    clear = Recorder.async_clear_statistics

    def _add(hass, metadata, statistics):
        statistics = list(statistics)
        calls.append(("write", metadata["statistic_id"], len(statistics)))
        async_add_external_statistics(hass, metadata, statistics)

    def _clear(self, statistic_ids, **kw):
        calls.extend(("clear", sid, 0) for sid in statistic_ids)
        clear(self, statistic_ids, **kw)

    monkeypatch.setattr(cost_tracker, "async_add_external_statistics", _add)
    monkeypatch.setattr(Recorder, "async_clear_statistics", _clear)
    return calls


def _core(setup: Setup, first: date, last: date, share: float = 1.0) -> None:
    """Both "today" sensors of the core with their statistics."""
    for circuit, key in enumerate(("gas_consumption_heating_today", "hotwater_gas_consumption_today")):
        add_core_sensor(setup.hass, setup.vicare, key, setup.house.counter(first, last, circuit, share))


# ------------------------------------------------------------------ the whole way


async def test_costs_of_the_past_and_of_today(setup, writes) -> None:
    hass = setup.hass
    _core(setup, date(2025, 10, 31), date(2025, 12, 8), share=0.98)
    await setup.start(tariff("2025-01-01"))

    # Days from the core sensors, scaled to Viessmann's month, and from the lists.
    heating = await changes(hass, HEATING)
    assert heating["2025-11-01"] == 3.0
    assert heating["2025-11-30"] == 5.0
    assert heating["2025-12-09"] == 5.0
    assert heating["2025-12-10"] == 0.5  # today so far
    # November: 120 m³ heating, 30 m³ hot water, 30 days
    assert (await changes(hass, HEATING, "month"))["2025-11-01"] == 120.0
    assert (await changes(hass, HOT_WATER, "month"))["2025-11-01"] == 30.0
    assert (await changes(hass, TOTAL, "month"))["2025-11-01"] == 180.0
    # January to October only from the month list: 304 days
    year = round(sum((await changes(hass, TOTAL)).values()), 4)
    # 1 and 2 December are from the core too; the running month does not scale them.
    december = round(9 * 7 - 2 * 6 * 0.02 + 1.6, 2)
    assert year == round(304 * 5 + 180 + december, 4)

    assert setup.state("gas_cost_previous_day").state == "7.0"
    month = setup.state("gas_cost_previous_month")
    assert month.state == "180.0"
    assert month.attributes["unit_of_measurement"] == "EUR"
    assert month.attributes["device_class"] == "monetary"
    assert "state_class" not in month.attributes
    assert {k: month.attributes[k] for k in (
        "period", "gas", "gas_unit", "energy_kwh", "energy_cost", "standing_charge",
        "heating_cost", "hot_water_cost", "estimated_days", "missing_days",
    )} == {
        "period": "2025-11", "gas": 150.0, "gas_unit": "m³", "energy_kwh": 1500.0, "energy_cost": 150.0,
        "standing_charge": 30.0, "heating_cost": 120.0, "hot_water_cost": 30.0,
        "estimated_days": 0, "missing_days": 0,
    }
    assert month.attributes["history"]["2025-10"] == {"cost": 155.0, "estimated": True}
    assert month.attributes["history"]["2025-11"] == {"cost": 180.0, "estimated": False}
    assert list(setup.state("gas_cost_previous_day").attributes["history"])[-1] == "2025-12-09"
    assert setup.state("gas_cost_current_month").state == str(december)
    assert "history" not in setup.state("gas_cost_current_month").attributes
    assert setup.state("gas_cost_current_year").state == str(round(304 * 5 + 180 + december, 2))
    # Nothing before the first tariff
    assert setup.state("gas_cost_previous_year").state == "unknown"

    # Only our own cost statistics were touched.
    assert {sid for _, sid, _ in writes} == set(COSTS)
    assert "clear" not in {what for what, _, _ in writes}
    ids = {i["statistic_id"]: i for i in await hass.async_add_executor_job(list_statistic_ids, hass)}
    assert ids[TOTAL]["name"] == "E3 Vitodens 200 gas cost total incl. standing charge (daily, Viessmann)"
    assert ids[TOTAL]["statistics_unit_of_measurement"] == "EUR"


async def test_costs_of_the_heating_season(setup) -> None:
    """With the month it starts with there are two more sensors; without it they go."""
    hass = setup.hass
    seasons = ("gas_cost_current_season", "gas_cost_previous_season")
    await setup.start(tariff("2025-01-01"))
    assert [entity_id(hass, key) for key in seasons] == [None, None]

    hass.config_entries.async_update_entry(setup.entry, options={**setup.entry.options, CONF_SEASON_START: 11})
    await settle(hass)
    current, previous = (setup.state(key) for key in seasons)
    months = setup.entry.runtime_data.costs["gas"].periods[IDENT].month
    assert current.attributes["period"] == "2025/26"
    # November and what there is of December
    assert float(current.state) == pytest.approx(months["2025-11"].cost + months["2025-12"].cost, abs=0.01)
    assert "history" not in current.attributes and "state_class" not in current.attributes
    assert {"energy_kwh", "heating_cost", "hot_water_cost", "estimated_days", "missing_days"} <= current.attributes.keys()
    assert previous.attributes["period"] == "2024/25"
    # The tariff begins in January: November and December 2024 have none.
    assert previous.attributes["missing_days"] == 61
    assert list(previous.attributes["history"]) == ["2024/25"]
    assert previous.attributes["friendly_name"].endswith("Gas cost previous heating season")

    # In November the running season becomes the previous one.
    tracker = setup.entry.runtime_data.costs["gas"]
    assert period_label("season", True, date(2026, 10, 31), 11) == "2025/26"
    assert period_label("season", False, date(2026, 11, 1), 11) == "2025/26"
    assert tracker.season_start == 11

    hass.config_entries.async_update_entry(setup.entry, options={})
    await settle(hass)
    assert [entity_id(hass, key) for key in seasons] == [None, None]
    assert setup.state("gas_cost_current_year") is not None


async def test_statistics_of_others_are_only_read(setup, writes) -> None:
    """Our own gas statistic belongs to the diary only with the import switched on."""
    hass = setup.hass
    _core(setup, date(2025, 11, 1), date(2025, 12, 8))
    await settle(hass)
    foreign = ("sensor.core_heating_today", "sensor.core_hot_water_today")
    before = [await rows(hass, sid) for sid in foreign]
    own = f"vicare_extras:{IDENT}_gas_heating"
    add_gas_statistic(hass, own, {date(2025, 6, 1) + timedelta(days=i): 2.0 for i in range(7)})
    await settle(hass)
    ours = await rows(hass, own)
    assert len(ours) == 7
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16", price=0.2))
    await setup.change_tariff("2025-11-16", price=0.3)
    await setup.delete_tariff("2025-01-01")
    await setup.delete_tariff("2025-11-16")
    assert {sid for what, sid, _ in writes if what == "clear"} == set(COSTS)
    assert {sid for _, sid, _ in writes} == set(COSTS)
    assert [await rows(hass, sid) for sid in foreign] == before
    assert await rows(hass, own) == ours


async def test_unchanged_costs_are_not_written_again(setup, writes) -> None:
    await setup.start(tariff("2025-01-01"))
    writes.clear()
    await setup.poll(local(TODAY, 12, 1))
    await setup.crash()
    await setup.restart()
    assert writes == []
    # Today's gas goes on: one row each.
    setup.house = House(lambda day: _gas(day) if day != TODAY else (8.0, 2.0))
    await setup.poll(local(TODAY, 18))
    assert writes == [("write", sid, 1) for sid in COSTS]


# -------------------------------------------------------------------- tariffs change


async def test_corrected_price_rewrites_from_its_date(setup, writes) -> None:
    hass = setup.hass
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16", price=0.2, standing=730.0))
    before = await changes(hass, TOTAL)
    # Only the month is known: 5 m³ for each day
    assert (before["2025-11-15"], before["2025-11-16"]) == (5 + 1, 5 * 2 + 2)
    diary = setup.entry.runtime_data.gas.diary.dump()
    writes.clear()
    await setup.change_tariff("2025-11-16", price=0.3)
    after = await changes(hass, TOTAL)
    assert after["2025-11-16"] == 5 * 3 + 2
    assert {d: c for d, c in after.items() if d < "2025-11-16"} == {
        d: c for d, c in before.items() if d < "2025-11-16"
    }
    # 25 days from 16 Nov on, nothing cleared, no quantity changed
    assert writes == [("write", sid, 25) for sid in COSTS]
    assert setup.entry.runtime_data.gas.diary.dump() == diary
    sums = [row["sum"] for row in await rows(hass, TOTAL)]
    assert sums == sorted(sums)


async def test_deleted_tariff_takes_its_days_out(setup, writes) -> None:
    hass = setup.hass
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16"))
    before = await changes(hass, TOTAL)
    writes.clear()
    await setup.delete_tariff("2025-01-01")
    after = await changes(hass, TOTAL)
    assert min(after) == "2025-11-16"
    assert after == {d: c for d, c in before.items() if d >= "2025-11-16"}
    assert writes == [call for sid in COSTS for call in (("clear", sid, 0), ("write", sid, 25))]
    # Looked up once more in the next pass, nothing left to do.
    writes.clear()
    await setup.poll(local(TODAY, 12, 5))
    assert writes == []


async def test_last_tariff_deleted_and_entered_again(setup, hass_storage) -> None:
    """The sensors and costs go, the diary stays and goes on."""
    hass = setup.hass
    await setup.start(tariff("2025-01-01"))
    before = await changes(hass, TOTAL)
    await setup.delete_tariff("2025-01-01")
    assert entity_id(hass, "gas_cost_previous_month") is None
    assert [await rows(hass, sid) for sid in COSTS] == [[], [], []]
    await setup.poll(local(TODAY + timedelta(days=1), 13))
    await setup.crash()
    setup.add_tariff("2025-01-01")
    await setup.restart()
    after = await changes(hass, TOTAL)
    assert {d: c for d, c in after.items() if d < "2025-12-10"} == {
        d: c for d, c in before.items() if d < "2025-12-10"
    }
    assert after["2025-12-10"] == 7.0
    assert setup.state("gas_cost_previous_month").state == "180.0"


@pytest.mark.parametrize("change", ["price", "delete"])
async def test_each_change_reloads_once(setup, change) -> None:
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16"))
    with patch.object(setup.hass.config_entries, "async_reload", wraps=setup.hass.config_entries.async_reload) as reload:
        if change == "price":
            await setup.change_tariff("2025-11-16", price=0.3)
        else:
            await setup.delete_tariff("2025-11-16")
    assert reload.call_count == 1


# ------------------------------------------------------------ stopped in between


async def test_stopped_between_clearing_and_writing(setup, monkeypatch) -> None:
    """The clearing is done, the writing is lost: the next start writes everything again."""
    hass = setup.hass
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16"))
    expected = {d: c for d, c in (await changes(hass, TOTAL)).items() if d >= "2025-11-16"}
    with monkeypatch.context() as lost, patch.object(CostTracker, "async_stop", _nothing):
        lost.setattr(cost_tracker, "async_add_external_statistics", lambda *args: None)
        await setup.delete_tariff("2025-01-01")
        assert [await rows(hass, sid) for sid in COSTS] == [[], [], []]
        await setup.crash()
    await setup.restart()
    assert await changes(hass, TOTAL) == expected
    assert [len(await rows(hass, sid)) for sid in COSTS] == [25, 25, 25]
    assert (await rows(hass, TOTAL))[-1]["sum"] == pytest.approx(sum(expected.values()))


async def test_lost_write_is_found_without_a_restart(setup, monkeypatch) -> None:
    hass = setup.hass
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16"))
    with monkeypatch.context() as lost:
        lost.setattr(cost_tracker, "async_add_external_statistics", lambda *args: None)
        await setup.delete_tariff("2025-01-01")
        assert await rows(hass, TOTAL) == []
    await setup.poll(local(TODAY, 12, 1))
    assert len(await rows(hass, TOTAL)) == 25


async def test_cost_statistics_are_checked_every_hour(setup, monkeypatch) -> None:
    """Somebody deletes a cost statistic in the developer tools."""
    hass = setup.hass
    clock = [1000.0]
    monkeypatch.setattr(cost_tracker, "time_monotonic", lambda: clock[0])
    await setup.start(tariff("2025-11-16"))
    get_instance(hass).async_clear_statistics([TOTAL])
    await setup.poll(local(TODAY, 12, 1))
    assert await rows(hass, TOTAL) == []
    clock[0] += cost_tracker.RETRY_SECONDS
    await setup.poll(local(TODAY, 13, 1))
    assert len(await rows(hass, TOTAL)) == 25


@pytest.mark.parametrize("waits", [True, False])
async def test_tariff_deleted_and_entered_again_while_the_recorder_is_busy(setup, monkeypatch, waits) -> None:
    """The clearing is still in the queue when the next tracker compares.

    It waits for the queue. A job that has just left the queue is not waited
    for, then the next pass finds the difference.
    """
    hass = setup.hass
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16", price=0.2))
    before = await changes(hass, TOTAL)
    if not waits:
        monkeypatch.setattr(Recorder, "async_block_till_done", _nothing)
    release = threading.Event()
    # The recorder thread is busy, as during a backup or the nightly purge.
    get_instance(hass).async_clear_statistics([], on_done=lambda: release.wait(10))

    async def _a_moment() -> None:
        for _ in range(20):
            await hass.async_add_executor_job(threading.Event().wait, 0.005)

    hass.config_entries.async_remove_subentry(setup.entry, "tariff_2025-01-01")
    await _a_moment()
    setup.add_tariff("2025-01-01")
    await _a_moment()
    release.set()
    await settle(hass)
    if not waits:
        await setup.poll(local(TODAY, 12, 1))
    assert await changes(hass, TOTAL) == before


async def test_tariff_changed_during_the_setup(setup, monkeypatch) -> None:
    """The second one is deleted while the entry still loads because of the first."""
    hass = setup.hass
    await setup.start(tariff("2025-01-01"), tariff("2025-10-01"), tariff("2025-11-16"))
    real = hass.config_entries.async_forward_entry_setups

    async def _forward(entry, platforms):
        monkeypatch.setattr(hass.config_entries, "async_forward_entry_setups", real)
        hass.config_entries.async_remove_subentry(entry, "tariff_2025-10-01")
        await real(entry, platforms)

    monkeypatch.setattr(hass.config_entries, "async_forward_entry_setups", _forward)
    await setup.delete_tariff("2025-01-01")
    await settle(hass)
    assert min(await changes(hass, TOTAL)) == "2025-11-16"
    assert [t.valid_from for t in setup.entry.runtime_data.gas.tariffs] == [date(2025, 11, 16)]


async def test_reload_while_the_diary_is_being_written(setup, hass_storage) -> None:
    """The delayed save has begun, but its file is not there yet: stopping waits for it."""
    hass = setup.hass
    await setup.start(tariff("2025-11-16"))
    tracker = setup.entry.runtime_data.gas
    setup.report(local(TODAY + timedelta(days=1), 13))
    await setup.entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    before = json.dumps(hass_storage[DIARY])
    writing, go_on = asyncio.Event(), asyncio.Event()
    real = Store._async_write_data

    async def _slow(self, data):
        if not writing.is_set():
            data["data"] = data.pop("data_func")()  # asked for the data, not written yet
            writing.set()
            await go_on.wait()
        await real(self, data)

    with patch.object(Store, "_async_write_data", _slow):
        write = hass.async_create_task(tracker._store._async_handle_write_data())
        await writing.wait()
        stop = hass.async_create_task(tracker.async_stop())
        for _ in range(5):
            await asyncio.sleep(0)
        assert json.dumps(hass_storage[DIARY]) == before
        assert not stop.done()
        go_on.set()
        await stop
        assert "2025-12-10" in hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["days"]
        await write


async def test_diary_is_on_disk_before_a_statistic_is_cleared(setup, hass_storage, monkeypatch) -> None:
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16"))
    seen: list[bool] = []
    clear = Recorder.async_clear_statistics

    def _clear(self, statistic_ids, **kw):
        tracker = setup.entry.runtime_data.gas
        seen.append(json.loads(json.dumps(hass_storage[DIARY]["data"])) == json.loads(json.dumps(tracker.diary.dump())))
        clear(self, statistic_ids, **kw)

    monkeypatch.setattr(Recorder, "async_clear_statistics", _clear)
    # New days arrive together with the change.
    setup.report(local(TODAY + timedelta(days=1), 13))
    await setup.delete_tariff("2025-01-01")
    assert seen == [True, True, True]
    assert "2025-12-10" in hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["days"]


async def test_reload_while_the_recorder_is_read(setup, monkeypatch, writes) -> None:
    """Every tariff change cancels the running pass, wherever it is."""
    hass = setup.hass
    await setup.start(tariff("2025-01-01"), tariff("2025-11-16"))
    expected = await changes(hass, TOTAL)
    real = CostTracker._async_rows
    stuck = asyncio.Event()

    async def _wait(self, *args, **kw):
        stuck.set()
        await asyncio.Event().wait()

    writes.clear()
    monkeypatch.setattr(CostTracker, "_async_rows", _wait)
    hass.config_entries.async_remove_subentry(setup.entry, "tariff_2025-01-01")
    async with asyncio.timeout(5):
        await stuck.wait()
    assert writes == []
    monkeypatch.setattr(CostTracker, "_async_rows", real)
    assert await hass.config_entries.async_reload(setup.entry.entry_id)
    await settle(hass)
    assert await changes(hass, TOTAL) == {d: c for d, c in expected.items() if d >= "2025-11-16"}


# ----------------------------------------------------------------- a lost diary


async def test_lost_diary_keeps_the_old_costs(setup, hass_storage, caplog) -> None:
    """The months of the list are gone too: those days keep the cost they had."""
    hass = setup.hass
    await setup.start(tariff("2025-01-01"))
    before = {sid: await changes(hass, sid) for sid in COSTS}
    await setup.crash()
    del hass_storage[DIARY]
    # Only the newest days are left in the lists.
    now = local(TODAY, 13, 5)
    features = setup.house.features(now)
    for feat in features:
        feat["properties"] = {"day": feat["properties"]["day"]}
    setup.boiler.report(features, now)
    setup.move_to(now)
    await setup.restart()
    after = {sid: await changes(hass, sid) for sid in COSTS}
    for sid in COSTS:
        assert after[sid].pop("2025-12-10") > before[sid].pop("2025-12-10")  # today went on
    assert after == before
    assert "day(s) the gas diary knows nothing about" in caplog.text
    kept = hass_storage[DIARY]["data"]["devices"][IDENT]["kept"]
    assert set(kept) == {"heating", "dhw", "total"}
    assert "2025-11-30" in kept["total"] and "2025-12-09" not in kept["total"]
    # They survive the next start and a price change, which only reaches known days.
    await setup.crash()
    await setup.restart()
    await setup.change_tariff("2025-01-01", price=0.2)
    later = await changes(hass, TOTAL)
    assert later["2025-11-30"] == before[TOTAL]["2025-11-30"]
    assert later["2025-12-09"] == 1 + 6 * 2
    assert setup.entry.runtime_data.gas.summary(IDENT)["kept_cost_days"] == len(kept["total"])


async def test_lost_diary_keeps_the_total_of_a_half_known_day(setup, hass_storage) -> None:
    """Only hot water can be worked out again; the total must not lose the heating."""
    hass = setup.hass
    await setup.start(tariff("2025-11-16"))
    before = {sid: await changes(hass, sid) for sid in COSTS}
    await setup.crash()
    del hass_storage[DIARY]
    now = local(TODAY, 12, 30)
    heating, hot_water = setup.house.features(now)
    heating["properties"] = {"day": heating["properties"]["day"]}
    setup.boiler.report([heating, hot_water], now)
    setup.move_to(now)
    await setup.restart()
    assert {sid: await changes(hass, sid) for sid in COSTS} == before


async def test_diary_from_an_old_backup(setup, hass_storage) -> None:
    """The database is newer, as with an external one: its costs since then stay."""
    hass = setup.hass
    start = date(2025, 11, 18)
    await setup.start(tariff("2025-11-16"), today=start)
    old = json.loads(json.dumps(hass_storage[DIARY]))
    for days in range(1, 23):
        await setup.poll(local(start + timedelta(days=days), 1 + days % 2 * 2, days))
    before = await changes(hass, HEATING)
    await setup.crash()
    hass_storage[DIARY] = old
    now = local(TODAY, 13, 30)
    features = setup.house.features(now)
    for feat in features:
        feat["properties"] = {"day": feat["properties"]["day"]}
    setup.boiler.report(features, now)
    setup.move_to(now)
    await setup.restart()
    after = await changes(hass, HEATING)
    assert after.keys() == before.keys()
    assert {day for day, cost in after.items() if "2025-11-19" <= day < "2025-12-10"} == {
        day for day, cost in before.items() if "2025-11-19" <= day < "2025-12-10" and cost == after[day]
    }


async def test_unreadable_diary_changes_nothing(setup, hass_storage, writes, caplog) -> None:
    hass = setup.hass
    await setup.start(tariff("2025-01-01"))
    before = await rows(hass, TOTAL)
    await setup.crash()
    hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["days"]["2025-12-09"] = [5.0, "new", True]
    damaged = json.dumps(hass_storage[DIARY])
    writes.clear()
    await setup.restart()
    await setup.poll(local(TODAY + timedelta(days=1)))
    assert setup.entry.state is ConfigEntryState.LOADED
    assert "The gas diary cannot be read" in caplog.text
    assert writes == []
    assert await rows(hass, TOTAL) == before
    assert json.dumps(hass_storage[DIARY]) == damaged
    assert setup.state("gas_cost_previous_month").state == "unknown"
    assert setup.state("gas_consumption_heating_previous_day").state == "5.0"


async def test_newer_diary_version_does_not_stop_the_integration(setup, hass_storage, writes) -> None:
    """After going back to an older release."""
    await setup.start(tariff("2025-01-01"))
    await setup.crash()
    hass_storage[DIARY]["version"] = 99
    writes.clear()
    await setup.restart()
    assert setup.entry.state is ConfigEntryState.LOADED
    assert writes == []
    assert hass_storage[DIARY]["version"] == 99


# -------------------------------------------------------------------- day changes


async def test_midnight(setup, writes) -> None:
    """Yesterday keeps what was seen of it until the list has moved on."""
    hass = setup.hass
    _core(setup, date(2025, 11, 1), date(2025, 12, 8))
    await setup.start(tariff("2025-11-16"))
    late = local(TODAY, 23, 55)
    setup.move_to(late)
    features = setup.house.features(late)
    for feat in features:
        feat["properties"]["day"]["value"][0] = {"heating": 4.8, "dhw": 1.0}[feat["feature"].rsplit(".", 1)[1]]
        feat["properties"]["month"]["value"][0] = {"heating": 49.8, "dhw": 10.0}[feat["feature"].rsplit(".", 1)[1]]
    setup.boiler.report(features, late)
    await setup.poll(late, report=False)
    assert setup.state("gas_cost_current_month").state == str(9 * 7 + 6.8)
    writes.clear()

    # 00:05: nothing new from Viessmann, the timestamp is still yesterday's.
    await setup.poll(local(TODAY + timedelta(days=1), 0, 5), report=False)
    assert setup.state("gas_cost_current_month").state == str(9 * 7 + 6.8)
    assert setup.state("gas_cost_previous_day").state == "6.8"
    assert setup.state("gas_cost_previous_day").attributes["period"] == "2025-12-10"
    assert (await changes(hass, TOTAL))["2025-12-10"] == 6.8

    # 00:40: the lists have moved on.
    await setup.poll(local(TODAY + timedelta(days=1), 0, 40))
    assert setup.state("gas_cost_previous_day").state == "7.0"
    assert setup.state("gas_cost_previous_day").attributes["estimated_days"] == 0
    daily = await changes(hass, TOTAL)
    assert (daily["2025-12-10"], daily["2025-12-11"]) == (7.0, 1.0)  # only the standing charge yet
    assert "clear" not in {what for what, _, _ in writes}


async def test_restart_without_current_data(setup, writes) -> None:
    """Today's gas is unknown until the core fetches again: its row stays."""
    hass = setup.hass
    await setup.start(tariff("2025-11-16"))
    before = await changes(hass, TOTAL)
    await setup.crash()
    features = [f for f in setup.house.features(local(TODAY)) if f["feature"].endswith("heating")]
    features[0]["properties"] = {"other": {"type": "number", "value": 1}}
    setup.boiler.report(features, local(TODAY, 12, 2))
    setup.move_to(local(TODAY, 12, 2))
    writes.clear()
    await setup.restart()
    assert await changes(hass, TOTAL) == before
    assert writes == []


@pytest.mark.parametrize("cheaper", [False, True])
async def test_diary_older_than_the_statistics(setup, hass_storage, writes, cheaper) -> None:
    """The power went out before the last two days were saved, and nothing new arrives.

    Their rows stay, also when a price changes at the same time; their sum
    follows the days before.
    """
    hass = setup.hass
    await setup.start(tariff("2025-11-16", price=0.2))
    before = await changes(hass, HEATING)
    await setup.crash()
    circuits = hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]
    for circuit in (circuits["heating"], circuits["dhw"]):
        del circuit["days"]["2025-12-09"]
        circuit["running_day"], circuit["running_months"] = None, {}
        # All of December from the diary, so nothing is filled from the month.
        for number in (1, 2):
            circuit["days"][f"2025-12-0{number}"] = circuit["days"]["2025-12-03"]
    if cheaper:
        subentry = setup.entry.subentries["tariff_2025-11-16"]
        hass.config_entries.async_update_subentry(
            setup.entry, subentry, data={**subentry.data, "price": 0.1}
        )
    features = [f for f in setup.house.features(local(TODAY)) if f["feature"].endswith("heating")]
    features[0]["properties"] = {"other": {"type": "number", "value": 1}}
    setup.boiler.report(features, local(TODAY, 12, 2))
    setup.move_to(local(TODAY, 12, 2))
    writes.clear()
    await setup.restart()
    after = await changes(hass, HEATING)
    assert after.keys() == before.keys()
    assert {d: after[d] for d in ("2025-12-09", "2025-12-10")} == {"2025-12-09": 10.0, "2025-12-10": 1.0}
    assert after["2025-12-08"] == (5.0 if cheaper else 10.0)
    assert "clear" not in {what for what, _, _ in writes}
    # The next poll brings them back.
    await setup.poll(local(TODAY, 13, 5))
    assert (await changes(hass, HEATING))["2025-12-09"] == (5.0 if cheaper else 10.0)


async def test_new_month_before_the_list_moves_on(setup, writes) -> None:
    """Days filled from the running month stay after it, also while the month list stands still."""
    hass = setup.hass
    await setup.start(tariff("2025-11-16"), today=date(2025, 11, 30))
    before = await changes(hass, TOTAL)
    # 1 to 22 November from the month: 80 m³ heating; the list begins on the 23rd.
    assert before["2025-11-20"] == pytest.approx(80 / 22 + 2, abs=1e-3)
    writes.clear()
    midnight = local(date(2025, 12, 1), 0, 10)
    await setup.poll(midnight, report=False)
    frozen = setup.house.features(local(date(2025, 11, 30)))
    for feat in frozen:
        feat["timestamp"] = dt_util.as_utc(midnight).isoformat()
    setup.boiler.report(frozen, midnight)
    await setup.poll(midnight, report=False)
    after = await changes(hass, TOTAL)
    assert after.keys() == before.keys()
    # The 30th was last seen at noon; it shares what is left with the others.
    assert after["2025-11-20"] == pytest.approx(before["2025-11-20"], abs=0.2)
    assert after["2025-11-25"] == 7.0
    await setup.poll(local(date(2025, 12, 1), 13))
    assert setup.state("gas_cost_previous_month").state == str(round(7 * (80 / 22 + 2) + 8 * 7, 2))
    assert "clear" not in {what for what, _, _ in writes}


async def test_clock_behind_after_a_power_cut(setup, writes) -> None:
    """Nothing is taken out, and all is as before once the clock is right."""
    hass = setup.hass
    await setup.start(tariff("2025-11-16"))
    before = await rows(hass, TOTAL)
    await setup.crash()
    writes.clear()
    setup.move_to(local(date(2025, 11, 20)))
    await setup.restart()
    assert len(await rows(hass, TOTAL)) == len(before)
    assert "clear" not in {what for what, _, _ in writes}
    await setup.poll(local(TODAY, 12, 5))
    assert await rows(hass, TOTAL) == before


async def test_new_year(setup) -> None:
    """The closed year moves on, and its standing charge is that of its own days."""
    hass = setup.hass
    setup.house = House(lambda day: (5.0, 1.0))
    await setup.start(tariff("2024-01-01", standing=366.0), today=date(2025, 1, 1))
    assert setup.state("gas_cost_previous_day").attributes["period"] == "2024-12-31"
    assert setup.state("gas_cost_previous_day").state == "7.0"
    year = setup.state("gas_cost_previous_year")
    assert (year.attributes["period"], year.state) == ("2024", str(366 * 7.0))
    assert year.attributes["missing_days"] == 0
    assert setup.state("gas_cost_previous_month").attributes["period"] == "2024-12"
    current = setup.state("gas_cost_current_year")
    assert (current.attributes["period"], current.state) == ("2025", str(round(0.6 + 366 / 365, 2)))
    daily = await changes(hass, TOTAL)
    assert daily["2024-12-31"] == 7.0
    assert daily["2025-01-01"] == round(0.6 + 366 / 365, 4)
    assert sum(cost for day, cost in daily.items() if day < "2025") == 366 * 7


@pytest.mark.parametrize(
    ("today", "day", "start"),
    [
        (date(2025, 3, 31), "2025-03-30", "2025-03-29T23:00:00+00:00"),  # 23 hours
        (date(2025, 10, 27), "2025-10-26", "2025-10-25T22:00:00+00:00"),  # 25 hours
    ],
)
async def test_days_when_the_clock_changes(setup, today, day, start) -> None:
    hass = setup.hass
    _core(setup, today - timedelta(days=20), today - timedelta(days=1))
    await setup.start(tariff("2025-01-01"), today=today)
    measured = setup.entry.runtime_data.gas.diary.devices[IDENT].circuits["heating"]
    assert all(m.complete for d, m in measured.days.items() if d > today - timedelta(days=20))
    daily = await changes(hass, TOTAL)
    around = [(date.fromisoformat(day) + timedelta(days=i)).isoformat() for i in (-1, 0)]
    assert [daily[d] for d in around] == [5.0, 5.0]
    row = next(r for r in await rows(hass, TOTAL) if r["day"].isoformat() == day)
    assert dt_util.utc_from_timestamp(row["start"]).isoformat() == start
    # Each day has exactly one row.
    days = [r["day"] for r in await rows(hass, TOTAL)]
    assert len(days) == len(set(days))


async def test_changed_time_zone_moves_the_days(setup) -> None:
    """Rows on the old hours are replaced, not doubled."""
    hass = setup.hass
    await setup.start(tariff("2025-11-16"))
    before = await changes(hass, TOTAL)
    for zone in ("UTC", "Europe/Helsinki", "Asia/Kolkata"):
        await setup.crash()
        await hass.config.async_set_time_zone(zone)
        await setup.restart()
        assert await changes(hass, TOTAL) == before
        assert len(await rows(hass, TOTAL)) == len(before)


# ------------------------------------------------------------- what the core knows


async def test_jump_back_in_the_core_statistic(setup) -> None:
    """A gap, then a sum far below the one before: the day is filled from the month."""
    hass = setup.hass
    setup.house = House(lambda day: (2.0, 0.0))
    before = setup.house.counter(date(2025, 11, 1), date(2025, 11, 10), start=900.0)
    after = setup.house.counter(date(2025, 11, 15), date(2025, 12, 8))
    add_core_sensor(hass, setup.vicare, "gas_consumption_heating_today", before | after)
    await setup.start(tariff("2025-11-01", standing=0.0))
    november = await changes(hass, HEATING, "month")
    assert november["2025-11-01"] == 60.0
    daily = await changes(hass, HEATING)
    assert all(value == 2.0 for day, value in daily.items() if day < "2025-12-10")
    circuit = setup.entry.runtime_data.gas.diary.devices[IDENT].circuits["heating"]
    assert circuit.rejected == {date(2025, 11, 1): "too_high", date(2025, 11, 15): "backwards"}


def test_gas_counted_after_midnight_is_no_jump() -> None:
    """The last 0.4 m³ of the day before arrive after midnight, then the counter starts again."""
    first = datetime(2025, 11, 1, 23, tzinfo=dt_util.UTC)
    counter = {first: (6.0, 100.0)}
    for hour in range(24):
        state = 5.0 * (hour + 1) / 24
        counter[first + timedelta(hours=hour + 1)] = (state, 100.4 + state)
    with patch.object(dt_util, "DEFAULT_TIME_ZONE", dt_util.UTC):
        days, rejected = cost_tracker.core_days(counter, "core_list", 0.1, TODAY)
    assert (days[date(2025, 11, 2)].value, days[date(2025, 11, 2)].complete) == (5.4, True)
    assert set(rejected) == {date(2025, 11, 1)}


async def test_frozen_list_freezes_the_list_sensor_of_the_core_too(setup) -> None:
    """The day list stands still from noon on: that sensor of the core keeps its value.

    Its days are not 0 m³. The summary sensor goes on and fills in, also for
    the day it happened.
    """
    hass = setup.hass
    end = TODAY + timedelta(days=14)
    for circuit, (listed, summary) in enumerate(
        (
            ("gas_consumption_heating_today", "gas_summary_consumption_heating_currentday"),
            ("hotwater_gas_consumption_today", "hotwater_gas_summary_consumption_heating_currentday"),
        )
    ):
        good = setup.house.counter(date(2025, 11, 1), end - timedelta(days=1), circuit)
        noon = good[dt_util.as_utc(local(TODAY, 12))]
        stuck = {start: row if row[1] <= noon[1] else noon for start, row in good.items()}
        add_core_sensor(hass, setup.vicare, listed, stuck)
        add_core_sensor(hass, setup.vicare, summary, good)
    await setup.start(tariff("2025-11-16"))
    frozen = setup.house.features(local(TODAY))
    for days in range(1, 15):
        # Not exactly a day apart: a timer due within microseconds of the
        # stopped clock keeps the event loop busy and starves the database.
        now = local(TODAY + timedelta(days=days), 1, days)
        for feat in frozen:
            feat["timestamp"] = dt_util.as_utc(now).isoformat()
        setup.boiler.report(frozen, now)
        await setup.poll(now, report=False)
    daily = await changes(hass, TOTAL)
    assert {cost for day, cost in daily.items() if "2025-12-03" <= day < "2025-12-24"} == {7.0}
    heating = setup.entry.runtime_data.gas.summary(IDENT)["circuits"]["heating"]
    assert heating["days_by_source"] == {"core_list": 32, "core_summary": 14, "list": 7}
    assert heating["rejected_days"] == {}  # each one was replaced


async def test_summary_sensors_and_other_units(setup) -> None:
    """Only the summary sensor has data, recorded in ft³; another one is in kWh and no use."""
    hass = setup.hass
    to_feet = 35.31466672
    counter = setup.house.counter(date(2025, 12, 1), date(2025, 12, 8))
    feet = {start: (state * to_feet, total * to_feet) for start, (state, total) in counter.items()}
    add_core_sensor(hass, setup.vicare, "gas_summary_consumption_heating_currentday", feet, "ft³")
    add_core_sensor(hass, setup.vicare, "gas_consumption_heating_today", counter, "kWh")
    await setup.start(tariff("2025-11-16"))
    days = setup.entry.runtime_data.gas.diary.devices[IDENT].circuits["heating"].days
    assert (days[date(2025, 12, 2)].source, days[date(2025, 12, 2)].value) == ("core_summary", 5.0)
    assert not days[date(2025, 12, 1)].complete  # nothing known of the midnight before


async def test_own_gas_statistic_is_used_for_older_days(setup) -> None:
    """Days our own import kept, which the list has lost since."""
    hass = setup.hass
    await setup.start(options={CONF_IMPORT_GAS: True}, today=date(2025, 11, 12))
    assert setup.entry.runtime_data.gas is None
    await setup.crash()
    setup.report(local(TODAY, 12, 1))
    setup.add_tariff("2025-11-01")
    await setup.restart()
    days = setup.entry.runtime_data.gas.diary.devices[IDENT].circuits["heating"].days
    assert {d: m.source for d, m in days.items()} == {
        **{date(2025, 11, d): "own" for d in range(5, 12)},
        **{date(2025, 12, d): "list" for d in range(3, 10)},
    }
    assert (await changes(hass, TOTAL, "month"))["2025-11-01"] == 180.0


# ---------------------------------------------------------------- other installations


async def test_year_of_a_device_that_only_lists_years(setup) -> None:
    """Nothing else is known of 2024; one tariff covers it."""
    house = setup.house

    def _years(now: datetime, unit: str) -> list[dict[str, Any]]:
        features = house.features(now, unit)
        for feat in features:
            feat["properties"] = {"year": feat["properties"]["year"]}
        return features

    setup.house = SimpleNamespace(features=_years)
    await setup.start(tariff("2024-01-01"))
    year = setup.state("gas_cost_previous_year")
    assert year.state == str(366 * 4.0 + 365)  # 4 m³ a day, 1.00 a day for the meter
    assert (year.attributes["gas"], year.attributes["estimated_days"]) == (1464.0, 366)


async def test_fuel_cell_without_a_total_yet(setup) -> None:
    """Heating and hot water are not all the gas: the days stay marked until the total is there."""
    hass = setup.hass
    house = setup.house
    fuel_cell = feature("heating.fuelCell.statistics", {"operationHours": num(1)})

    def _features(now: datetime, unit: str) -> list[dict[str, Any]]:
        return [*house.features(now, unit), fuel_cell]

    setup.house = SimpleNamespace(features=_features)
    await setup.start(tariff("2024-01-01"))
    state = setup.state("gas_cost_previous_day")
    assert (state.state, state.attributes["missing_days"]) == ("7.0", 1)
    # Nor is the year completed from heating and hot water alone.
    assert setup.state("gas_cost_previous_year").attributes["missing_days"] == 366

    def _with_total(now: datetime, unit: str) -> list[dict[str, Any]]:
        heating, hot_water = house.features(now, unit)
        total = {**heating, "feature": "heating.gas.consumption.total", "properties": {}}
        for period, prop in heating["properties"].items():
            values = [a + b + 10 for a, b in zip(prop["value"], hot_water["properties"][period]["value"], strict=True)]
            total["properties"][period] = {**prop, "value": values}
        return [heating, hot_water, total, fuel_cell]

    setup.house = SimpleNamespace(features=_with_total)
    await setup.poll(local(TODAY, 13, 5))
    await setup.poll(local(TODAY + timedelta(days=1), 12))
    state = setup.state("gas_cost_previous_day")
    assert (state.state, state.attributes["missing_days"]) == ("17.0", 0)
    assert setup.state("gas_cost_previous_year").attributes["missing_days"] == 0
    assert (await changes(hass, TOTAL))["2025-12-10"] == 17.0


async def test_fuel_cell_seen_later_marks_the_days(setup) -> None:
    """The same values, but now it is known that they are not all the gas."""
    await setup.start(tariff("2025-11-16"))
    assert setup.state("gas_cost_previous_day").attributes["missing_days"] == 0
    now = local(TODAY)
    cell = feature("heating.fuelCell.statistics", {"operationHours": num(1)})
    setup.boiler.report([*setup.house.features(now), cell], now)
    await setup.poll(local(TODAY, 12, 1), report=False)
    assert setup.state("gas_cost_previous_day").attributes["missing_days"] == 1


async def test_device_in_kwh(setup) -> None:
    setup.house = House(lambda day: (50.0, 10.0))
    setup.unit = "kilowattHour"
    await setup.start(tariff("2025-11-01", factor=10.0))
    state = setup.state("gas_cost_previous_day")
    assert state.state == "7.0"
    assert state.attributes["gas_unit"] == "kWh"
    assert (await changes(setup.hass, TOTAL, "month"))["2025-11-01"] == 30 * 7


async def test_two_boilers_share_no_standing_charge(recorder_mock, extras_hass, hass_storage, freezer) -> None:
    hass = extras_hass
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(local(TODAY))
    setup = Setup(hass, freezer, boilers=2)
    for now in (local(TODAY - timedelta(days=1), 20), local(TODAY)):
        setup.report(now, 0)
        setup.report(now, 1)
        if setup.entry is None:
            setup.entry = add_extras_entry(hass, {}, subentries_data=[tariff("2025-11-01")])
            assert await hass.config_entries.async_setup(setup.entry.entry_id)
            await settle(hass)
        else:
            await setup.poll(now, report=False)
    for ident in ("7633_dev_1", "7633_dev_2"):
        state = hass.states.get(entity_id(hass, "gas_cost_previous_day", ident))
        assert (state.state, state.attributes["standing_charge"]) == ("6.0", 0)


async def test_without_the_recorder_there_are_still_sensors(extras_hass, hass_storage, freezer) -> None:
    hass = extras_hass
    await hass.config.async_set_time_zone("Europe/Berlin")
    setup = Setup(hass, freezer)
    setup.report(local(TODAY - timedelta(days=1), 20))
    setup.entry = add_extras_entry(hass, {}, subentries_data=[tariff("2025-01-01")])
    assert await hass.config_entries.async_setup(setup.entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    setup.report(local(TODAY))
    await setup.entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert setup.state("gas_cost_previous_month").state == "180.0"


async def test_removing_the_integration_removes_the_diary(setup, hass_storage) -> None:
    await setup.start(tariff("2025-11-16"))
    assert DIARY in hass_storage
    await setup.hass.config_entries.async_remove(setup.entry.entry_id)
    await settle(setup.hass)
    assert DIARY not in hass_storage
    assert len(await rows(setup.hass, TOTAL)) == 25  # the costs stay


async def test_diagnostics_without_prices_and_quantities(setup) -> None:
    setup.house = House(lambda day: (3.217, 0.0) if day != TODAY - timedelta(days=1) else (7.919, 0.0))
    _core(setup, date(2025, 11, 1), date(2025, 12, 8))
    await setup.start(tariff("2025-11-16", price=0.1234567, factor=11.3579, standing=271.83))
    result = await async_get_config_entry_diagnostics(setup.hass, setup.entry)
    device = result["devices"][0]
    costs = device.pop("gas_costs")
    assert costs["tariffs"] == 1
    assert costs["circuits"]["heating"]["days_by_source"] == {"core_list": 32, "list": 7}
    assert costs["circuits"]["heating"]["months"] == 12
    text = json.dumps(costs, default=str)
    for secret in ("3.217", "7.919", "0.1234567", "11.3579", "271.83"):
        assert secret not in text
    # The lists themselves are part of the raw features, as before.
    device.pop("features")
    assert "0.1234567" not in json.dumps(result, default=str)
    assert "271.83" not in json.dumps(result, default=str)


async def test_errors_are_logged_once(setup, monkeypatch, caplog) -> None:
    await setup.start(tariff("2025-11-16"))

    def _boom(self, today):
        raise RuntimeError("broken")

    with monkeypatch.context() as broken, caplog.at_level(logging.DEBUG, cost_tracker.__name__):
        broken.setattr(CostTracker, "_work_out", _boom)
        await setup.poll(local(TODAY, 12, 1))
        await setup.poll(local(TODAY, 12, 2))
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert [r.getMessage() for r in errors] == ["Could not update the gas costs"]
    await setup.poll(local(TODAY, 12, 3))
    assert setup.state("gas_cost_previous_day").state == "7.0"
