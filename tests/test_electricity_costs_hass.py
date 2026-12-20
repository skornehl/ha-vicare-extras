"""Electricity tariffs, costs and sensors against a real recorder (needs the test harness).

The numbers are invented. The heat pump uses 10 kWh a day for heating until
15 November 2025 and 14 kWh after, and 3 kWh for hot water; a kWh costs 0.20,
from 16 November 0.25.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import MappingProxyType
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import get_metadata
from homeassistant.config_entries import ConfigEntryState, ConfigSubentry
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.const import CONF_IMPORT_ELECTRICITY, SUBENTRY_ELECTRICITY_TARIFF
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics

from .common import feature, num
from .gas_setup import IDENT, House, add_core_sensor, changes, entity_id, local, rows, settle
from .gas_setup import tariff as gas_tariff
from .test_gas_tracker_hass import TODAY, Setup, _gas, _quiet_database, writes  # noqa: F401 - fixtures

PREFIX = "heating.power.consumption."
HEATING = f"vicare_extras:{IDENT}_electricity_cost_heating"
HOT_WATER = f"vicare_extras:{IDENT}_electricity_cost_dhw"
TOTAL = f"vicare_extras:{IDENT}_electricity_cost_total"
COSTS = (HEATING, HOT_WATER, TOTAL)
USED = tuple(f"vicare_extras:{IDENT}_electricity_{circuit}" for circuit in ("heating", "dhw", "total"))
DIARY = "vicare_extras.extras_entry.electricity_diary"
GAS_DIARY = "vicare_extras.extras_entry.gas_diary"


def tariff(valid_from: str, price: float) -> dict[str, Any]:
    return {
        "data": {"valid_from": valid_from, "price": price}, "subentry_type": SUBENTRY_ELECTRICITY_TARIFF,
        "title": valid_from, "unique_id": f"electricity_tariff_{valid_from}", "subentry_id": f"power_{valid_from}",
    }


TARIFFS = (tariff("2025-01-01", 0.2), tariff("2025-11-16", 0.25))


def _power(day: date) -> tuple[float, float]:
    return (10.0 if day < date(2025, 11, 16) else 14.0), 3.0


class HeatPump(Setup):
    """Lists and summaries of a heat pump; what a list shows can be held back."""

    def __init__(self, hass, freezer, house: House | None = None) -> None:
        super().__init__(
            hass, freezer, house or House(_power, circuits=("heating", "dhw", "total"), prefix=PREFIX)
        )
        self.unit = "kilowattHour"
        # Lists that stopped, with the time they stopped at, and summaries that lie
        self.stopped: dict[str, datetime] = {}
        self.summaries: dict[str, float] = {}
        self.more: list[dict[str, Any]] = []

    def features(self, now: datetime) -> list[dict[str, Any]]:
        lists = self.house.features(now, self.unit)
        for item in lists:
            if (since := self.stopped.get(item["feature"].removeprefix(PREFIX))) is not None:
                # The timestamp goes on, the values do not.
                old, = (f for f in self.house.features(since, self.unit) if f["feature"] == item["feature"])
                item["properties"] = old["properties"]
        summaries = [
            item for item in self.house.features(now, self.unit, summary=True) if not item["feature"].endswith("total")
        ]
        for item in summaries:
            if (value := self.summaries.get(item["feature"].rsplit(".", 1)[1])) is not None:
                item["properties"]["currentDay"] = num(value, self.unit)
        return [*lists, *summaries, *self.more]

    def report(self, now: datetime, device: int = 0) -> None:
        self.move_to(now)
        self.boiler.report(self.features(now), now, device)


@pytest.fixture
async def setup(recorder_mock, extras_hass, hass_storage, freezer):
    await extras_hass.config.async_set_time_zone("Europe/Berlin")
    extras_hass.config.currency = "EUR"
    freezer.move_to(local(TODAY))
    return HeatPump(extras_hass, freezer)


def _circuit(setup: HeatPump, name: str):
    return setup.entry.runtime_data.costs["electricity"].diary.devices[IDENT].circuits[name]


async def test_costs_of_a_heat_pump(setup, writes, hass_storage) -> None:  # noqa: F811
    hass = setup.hass
    await setup.start(*TARIFFS)
    # 15 days at 0.20 and 15 at 0.25. Nobody knows the days before the list:
    # the 375 kWh of the month are 12.5 kWh each.
    months = await changes(hass, HEATING, "month")
    november = await changes(hass, HEATING)
    assert months["2025-10-01"] == 62.0
    assert november["2025-11-10"] == pytest.approx(360 / 30 * 0.2, abs=1e-4)
    assert months["2025-11-01"] == pytest.approx(15 * 12 * 0.2 + 15 * 12 * 0.25, abs=1e-3)
    assert (november["2025-12-09"], november["2025-12-10"]) == (3.5, 0.35)  # a tenth so far today
    assert (await changes(hass, TOTAL))["2025-12-09"] == 4.25
    assert {sid for _, sid, _ in writes} == set(COSTS)
    known = await get_instance(hass).async_add_executor_job(lambda: get_metadata(hass, statistic_ids={TOTAL}))
    assert known[TOTAL][1]["name"] == "E3 Vitodens 200 electricity cost total (daily, Viessmann)"
    assert known[TOTAL][1]["unit_of_measurement"] == "EUR"

    state = setup.state("electricity_cost_previous_day")
    assert (state.state, state.attributes["unit_of_measurement"]) == ("4.25", "EUR")
    assert {key: state.attributes[key] for key in state.attributes if key not in (
        "unit_of_measurement", "device_class", "friendly_name", "history"
    )} == {
        "period": "2025-12-09", "energy_kwh": 17.0, "heating_cost": 3.5, "hot_water_cost": 0.75,
        "estimated_days": 0, "missing_days": 0,
    }
    assert setup.state("electricity_cost_previous_month").attributes["estimated_days"] == 30
    assert [setup.state(f"electricity_cost_{key}").state for key in ("previous_year", "current_year")] != ["unknown"] * 2
    assert entity_id(hass, "gas_cost_previous_day") is None
    assert DIARY in hass_storage and GAS_DIARY not in hass_storage


async def test_changed_price_and_deleted_tariff(setup) -> None:
    hass = setup.hass
    await setup.start(*TARIFFS)
    subentry = setup.entry.subentries["power_2025-11-16"]
    hass.config_entries.async_update_subentry(setup.entry, subentry, data={**subentry.data, "price": 0.5})
    await settle(hass)
    assert (await changes(hass, HEATING))["2025-12-09"] == 7.0
    for valid_from in ("2025-11-16", "2025-01-01"):
        hass.config_entries.async_remove_subentry(setup.entry, f"power_{valid_from}")
        await settle(hass)
    assert await rows(hass, HEATING) == []
    assert entity_id(hass, "electricity_cost_previous_day") is None
    # The diary goes on, so an entered tariff finds its days again.
    assert setup.entry.runtime_data.costs["electricity"].diary.devices[IDENT].circuits["heating"].days


async def test_lists_that_stop_for_three_days(setup) -> None:
    """Heating and total stand still, hot water goes on, the summary says 0: like issue #28."""
    hass = setup.hass
    await setup.start(*TARIFFS)
    stopped = local(TODAY)
    setup.stopped = {"heating": stopped, "total": stopped}
    setup.summaries = {"heating": 0.0}
    for days in (1, 2, 3):
        await setup.poll(local(TODAY + timedelta(days=days), 12 + days))
    last = TODAY + timedelta(days=3)
    yesterday = setup.state("electricity_cost_previous_day")
    assert yesterday.attributes["period"] == (last - timedelta(days=1)).isoformat()
    assert yesterday.attributes["estimated_days"] == 1
    history = yesterday.attributes["history"]
    assert [history[(TODAY + timedelta(days=i)).isoformat()]["estimated"] for i in (-1, 0, 1, 2)] == [False] + [True] * 3
    month = setup.state("electricity_cost_current_month").attributes
    # Today, too; 1 and 2 December were gone from the list before the start.
    assert month["estimated_days"] == 2 + 4
    # Nothing of it is in the list of measured days.
    assert max(day for day, m in _circuit(setup, "heating").days.items() if m.source == "list") < TODAY

    setup.stopped, setup.summaries = {}, {}
    for days in (4, 5):
        await setup.poll(local(TODAY + timedelta(days=days), 12 + days))
    heating = await changes(hass, HEATING)
    assert [heating[(TODAY + timedelta(days=i)).isoformat()] for i in range(5)] == [3.5] * 5
    month = setup.state("electricity_cost_current_month").attributes
    assert (month["estimated_days"], month["missing_days"]) == (2, 0)


async def test_running_value_that_stands_still(setup) -> None:
    """The closed days are right, but today's heating cannot be: 100 kWh of heat from 7 kWh."""
    await setup.start(*TARIFFS)
    assert setup.state("electricity_cost_current_month").attributes["estimated_days"] == 2
    setup.more = [
        feature(
            "heating.heat.production.summary.heating", {"currentDay": num(100.0, "kilowattHour")},
            timestamp=dt_util.as_utc(local(TODAY, 11)).isoformat(),
        )
    ]
    await setup.poll(local(TODAY, 13))
    assert setup.state("electricity_cost_current_month").attributes["estimated_days"] == 3


async def test_hot_water_that_was_not_updated_yet(setup) -> None:
    """Its list is still from before the first poll, so it is not read: it is missing, not 0."""
    old = dt_util.as_utc(local(TODAY - timedelta(days=2), 9)).isoformat()
    power = setup.features

    def late(now: datetime) -> list[dict[str, Any]]:
        return [{**f, "timestamp": old} if f["feature"].endswith("dhw") else f for f in power(now)]

    with patch.object(setup, "features", late):
        await setup.start(tariff("2024-01-01", 0.2))
    day, month, year = (setup.state(f"electricity_cost_previous_{key}").attributes for key in ("day", "month", "year"))
    assert (day["energy_kwh"], day["missing_days"], month["missing_days"], year["missing_days"]) == (14.0, 1, 30, 366)
    await setup.poll(local(TODAY, 14))
    day, month, year = (setup.state(f"electricity_cost_previous_{key}").attributes for key in ("day", "month", "year"))
    assert (day["energy_kwh"], day["missing_days"], month["missing_days"], year["missing_days"]) == (17.0, 0, 0, 0)


def _core(setup: HeatPump, first: date, last: date, share: float = 1.0) -> None:
    for circuit, key in enumerate((
        "energy_summary_consumption_heating_currentday", "energy_dhw_summary_consumption_heating_currentday",
        "power consumption today",
    )):
        add_core_sensor(setup.hass, setup.vicare, key, setup.house.counter(first, last, circuit, share), "kWh")


@pytest.mark.parametrize(("share", "estimated"), [(0.97, 0), (0.94, 30)])
async def test_days_of_the_core_sensors(setup, share: float, estimated: int) -> None:
    """They keep the days of November apart, and are only estimates in December.

    Without 6 %, 0.7 kWh of heating a day, the month does not confirm them.
    """
    _core(setup, date(2025, 10, 31), date(2025, 12, 8), share)
    await setup.start(*TARIFFS)
    heating = await changes(setup.hass, HEATING)
    assert (heating["2025-11-01"], heating["2025-11-30"]) == (2.0, 3.5)
    assert setup.state("electricity_cost_previous_month").attributes["estimated_days"] == estimated
    # 1 and 2 December are no longer in the day list, and their month is not over.
    month = setup.state("electricity_cost_current_month").attributes
    assert (month["estimated_days"], month["missing_days"]) == (2, 0)


async def test_statistic_of_1_4(setup, writes) -> None:  # noqa: F811
    """It is read, with a repaired day as repaired, and has only one writer: the import."""
    hass = setup.hass
    with_import = {CONF_IMPORT_ELECTRICITY: True}
    await setup.start(options=with_import)
    for days in range(1, 4):
        await setup.poll(local(TODAY + timedelta(days=days), 12 + days))
    before = {sid: await changes(hass, sid) for sid in USED}
    assert before[USED[0]]["2025-12-12"] == 14.0
    # 4 December was wrong by 5 kWh: "Adjust sum" moves the sum from there on.
    start = dt_util.as_utc(local(date(2025, 12, 4), 0))
    get_instance(hass).async_adjust_statistics(USED[0], start, -5.0, "kWh")
    await settle(hass)
    hass.config_entries.async_add_subentry(setup.entry, _subentry(TARIFFS[0]))
    await settle(hass)
    days = _circuit(setup, "heating").days
    assert (days[date(2025, 12, 4)].value, days[date(2025, 12, 5)].value) == (9.0, 14.0)
    assert {sid for _, sid, _ in writes} == set(COSTS)
    assert {sid: await changes(hass, sid) for sid in USED[1:]} == {sid: before[sid] for sid in USED[1:]}
    # The import goes on as before, with closed days only.
    await setup.poll(local(TODAY + timedelta(days=4), 16))
    heating = await changes(hass, USED[0])
    assert (heating["2025-12-13"], "2025-12-14" in heating) == (14.0, False)
    assert {sid for _, sid, _ in writes} == set(COSTS)


async def test_adjusted_sum_of_the_first_day_of_1_4(setup) -> None:
    """Finding 8: "Adjust sum" on the very first row of the 1.4 statistic counts as well."""
    hass = setup.hass
    await setup.start(options={CONF_IMPORT_ELECTRICITY: True})
    for days in range(1, 3):
        await setup.poll(local(TODAY + timedelta(days=days), 12 + days))
    first = min(await changes(hass, USED[0]))
    start = dt_util.as_utc(local(date.fromisoformat(first), 0))
    get_instance(hass).async_adjust_statistics(USED[0], start, -4.0, "kWh")
    await settle(hass)
    hass.config_entries.async_add_subentry(setup.entry, _subentry(TARIFFS[0]))
    await settle(hass)
    days = _circuit(setup, "heating").days
    day = date.fromisoformat(first)
    assert days[day].value == setup.house.used(day)[0] - 4.0


def _subentry(new: dict[str, Any]) -> ConfigSubentry:
    return ConfigSubentry(**{**new, "data": MappingProxyType(new["data"])})


async def test_cooling_is_in_the_total(setup) -> None:
    hass = setup.hass
    setup.house = House(_power, circuits=("heating", "dhw", "total"), extra=2.0, prefix=PREFIX)
    setup.more = [feature(f"{PREFIX}summary.cooling", {"currentYear": num(700.0, "kilowattHour")})]
    await setup.start(*TARIFFS)
    assert (await changes(hass, TOTAL))["2025-12-09"] == 19 * 0.25
    assert setup.state("electricity_cost_previous_day").attributes["energy_kwh"] == 19.0
    assert setup.state("electricity_cost_previous_day").attributes["estimated_days"] == 0


async def test_lists_that_never_add_up(setup) -> None:
    """The total of this heat pump is 2 kWh a day more, and it does not cool: which list is right?"""
    setup.house = House(_power, circuits=("heating", "dhw", "total"), extra=2.0, prefix=PREFIX)
    await setup.start(*TARIFFS)
    state = setup.state("electricity_cost_previous_day")
    assert (state.attributes["energy_kwh"], state.attributes["estimated_days"]) == (17.0, 1)


async def test_only_a_total(setup) -> None:
    """The auxiliary power of an older gas boiler."""
    setup.house = House(lambda day: (0.5, 0.2), circuits=("total",), prefix=PREFIX)
    await setup.start(*TARIFFS)
    state = setup.state("electricity_cost_previous_day")
    assert (state.state, state.attributes["energy_kwh"], state.attributes["missing_days"]) == ("0.17", 0.7, 0)
    assert (await changes(setup.hass, TOTAL))["2025-12-09"] == pytest.approx(0.175)
    assert await rows(setup.hass, HEATING) == []


async def test_next_to_gas(setup, hass_storage) -> None:
    """A gas boiler with both tariffs from the same day; each kind has its own diary."""
    gas = House(_gas)
    power = setup.features

    def both(now: datetime) -> list[dict[str, Any]]:
        return [*gas.features(now), *power(now)]

    with patch.object(setup, "features", both):
        await setup.start(gas_tariff("2025-01-01"), tariff("2025-01-01", 0.2))
    assert (setup.state("gas_cost_previous_day").state, setup.state("electricity_cost_previous_day").state) == ("7.0", "3.4")
    devices = (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"]
    assert (devices[0]["gas_costs"]["unit"], devices[0]["electricity_costs"]["unit"]) == ("m³", "kWh")
    # Electricity has neither bills nor entered months, and says why days are doubtful: flags and counts only.
    power_costs = devices[0]["electricity_costs"]
    assert not {"tariffs_with_a_bill", "bills_without_a_factor", "writes_electricity_statistic"} & power_costs.keys()
    assert {key: power_costs[key] for key in ("uses_total", "total_for_good", "contradicting_days", "contradicting_months")} == {
        "uses_total": False, "total_for_good": False, "contradicting_days": 0, "contradicting_months": 0,
    }
    assert {key: power_costs["circuits"]["heating"][key] for key in ("today_doubtful", "doubted_days", "unsure_months")} == {
        "today_doubtful": False, "doubted_days": 0, "unsure_months": 0,
    }
    assert "imported_months" in devices[0]["gas_costs"]["circuits"]["heating"]
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    assert hass_storage[GAS_DIARY]["data"]["devices"][IDENT]["unit"] == "m³"
    assert hass_storage[DIARY]["data"]["devices"][IDENT]["unit"] == "kWh"
    assert await setup.hass.config_entries.async_remove(setup.entry.entry_id)
    await settle(setup.hass)
    assert not {GAS_DIARY, DIARY} & hass_storage.keys()


async def test_unreadable_diary(setup, hass_storage, writes, caplog) -> None:  # noqa: F811
    hass_storage[DIARY] = {"version": 1, "minor_version": 1, "key": DIARY, "data": {"devices": {"x": {}}}}
    await setup.start(*TARIFFS)
    assert setup.entry.state is ConfigEntryState.LOADED
    assert setup.state("electricity_cost_previous_day").state == "unknown"
    assert "The electricity diary cannot be read" in caplog.text
    assert writes == []
    assert hass_storage[DIARY]["data"] == {"devices": {"x": {}}}


# ---------------------------------------------------------------------- the form


async def _open(setup: HeatPump, subentry_id: str | None = None):
    context = {"source": "user"} if subentry_id is None else {"source": "reconfigure", "subentry_id": subentry_id}
    return await setup.hass.config_entries.subentries.async_init(
        (setup.entry.entry_id, SUBENTRY_ELECTRICITY_TARIFF), context=context
    )


async def test_add_and_change_a_tariff(setup) -> None:
    flow = setup.hass.config_entries.subentries
    await setup.start()
    assert "electricity" not in setup.entry.runtime_data.costs
    result = await _open(setup)
    assert (result["type"], result["step_id"], result["errors"]) == (FlowResultType.FORM, "user", {})
    assert result["description_placeholders"] == {"currency": "EUR"}
    assert [str(key) for key in result["data_schema"].schema] == ["valid_from", "price", "price_entity"]
    result = await flow.async_configure(result["flow_id"], {"valid_from": "2025-1-1", "price": 0.2})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(setup.hass)
    subentry, = setup.entry.subentries.values()
    assert dict(subentry.data) == {"valid_from": "2025-01-01", "price": 0.2}
    assert (subentry.title, subentry.unique_id) == ("2025-01-01: 0.2 EUR/kWh", "electricity_tariff_2025-01-01")
    assert setup.state("electricity_cost_previous_day").state == "3.4"

    # The next one is filled in with the price of the latest; the date must differ.
    result = await _open(setup)
    suggested = {str(key): (key.description or {}).get("suggested_value") for key in result["data_schema"].schema}
    assert suggested == {"valid_from": None, "price": 0.2, "price_entity": None}
    result = await flow.async_configure(result["flow_id"], {"valid_from": "2025-01-01", "price": 0.3})
    assert result["errors"] == {"valid_from": "date_exists"}

    result = await _open(setup, subentry.subentry_id)
    assert result["step_id"] == "reconfigure"
    result = await flow.async_configure(result["flow_id"], {"valid_from": "2025-01-01", "price": 0.3})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reconfigure_successful")
    await settle(setup.hass)
    assert setup.state("electricity_cost_previous_day").state == "5.1"


async def test_no_device_for_a_tariff(setup) -> None:
    """An older heat pump; and one without current data."""
    await setup.start()
    setup.boiler.report([feature("heating.compressors.0", {"active": num(1)})], dt_util.now())
    await setup.entry.runtime_data.async_refresh()
    result = await _open(setup)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_electricity_device")
    setup.move_to(local(TODAY + timedelta(days=1)))
    await setup.entry.runtime_data.async_refresh()
    result = await _open(setup)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_current_data")


async def test_form_while_not_loaded(setup) -> None:
    await setup.start()
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    result = await _open(setup)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "entry_not_loaded")
