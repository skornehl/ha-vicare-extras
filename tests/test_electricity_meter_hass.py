"""A meter of the heat pump in the electricity costs, against a real recorder (needs the test harness).

The numbers are invented. By Viessmann's lists the heat pump uses 14 kWh a
day for heating and 3 kWh for hot water; a kWh costs 0.25. The meter counts
0.1 kWh in every five minutes.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from unittest.mock import patch

import pytest

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import StatisticsShortTerm
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import async_import_statistics, get_metadata
from homeassistant.components.recorder.util import session_scope
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.const import DOMAIN, SUBENTRY_ELECTRICITY_METER
from custom_components.vicare_extras.const import SUBENTRY_ELECTRICITY_TARIFF
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics
from custom_components.vicare_extras.settings_page import _electricity

from .common import feature, num
from .gas_setup import IDENT, changes, entity_id, local, settle
from .test_electricity_costs_hass import HEATING, HOT_WATER, TOTAL, HeatPump, setup, tariff  # noqa: F401 - fixtures
from .test_electricity_price_hass import STORE, dynamic, show
from .test_gas_tracker_hass import TODAY, _quiet_database  # noqa: F401 - fixtures

METER, ROD, POWER = "sensor.test_meter", "sensor.test_rod", "sensor.test_power"
YESTERDAY = TODAY - timedelta(days=1)
ISSUE = "meter_unavailable_extras_entry"
WINDOW = timedelta(minutes=5)
TARIFF = tariff("2025-01-01", 0.25)


def meter(since: date, **more: Any) -> dict[str, Any]:
    return {
        "data": {"device": IDENT, "meter": METER, "since": since.isoformat(), **more},
        "subentry_type": SUBENTRY_ELECTRICITY_METER, "title": "Heat pump",
        "unique_id": f"electricity_meter_{IDENT}", "subentry_id": "the_meter",
    }


async def count(hass, sensor: str, values: dict[datetime, float], power: bool = False) -> None:
    """Five-minute rows of the recorder: the running sum in kWh at the end of each window, or the mean in kW."""
    async_import_statistics(
        hass,
        {
            "source": "recorder", "statistic_id": sensor, "name": None, "has_sum": not power,
            "mean_type": StatisticMeanType.ARITHMETIC if power else StatisticMeanType.NONE,
            "unit_of_measurement": "kW" if power else "kWh", "unit_class": "power" if power else "energy",
        },
        [{"start": dt_util.as_utc(datetime(2025, 1, 1)), **({"mean": 0.0} if power else {"sum": 0.0, "state": 0.0})}],
    )
    await settle(hass)

    def _write() -> None:
        with session_scope(hass=hass) as session:
            metadata_id = get_instance(hass).statistics_meta_manager.get(session, sensor)[0]
            for start, value in values.items():
                at = dt_util.as_utc(start).timestamp()
                row = {"mean": value} if power else {"sum": value, "state": value}
                session.add(StatisticsShortTerm(metadata_id=metadata_id, start_ts=at, created_ts=at, **row))

    await get_instance(hass).async_add_executor_job(_write)


def steady(first: datetime, last: datetime, each: float = 0.1, start: float = 50.0) -> dict[datetime, float]:
    """The meter counts `each` in every window from `first` up to the one that begins at `last`."""
    rows = {first - WINDOW: start}
    at, total = first, start
    while at <= last:
        total += each
        rows[at] = total
        at += WINDOW
    return rows


def midnight(day: date) -> datetime:
    return local(day, 0)


def _attributes(setup: HeatPump, key: str) -> dict[str, Any]:  # noqa: F811
    return setup.state(f"electricity_cost_{key}").attributes


def _today(setup: HeatPump) -> Any:  # noqa: F811
    """The running day has no sensor."""
    return setup.entry.runtime_data.costs["electricity"].periods[IDENT].day[TODAY.isoformat()]


def _meter(setup: HeatPump) -> dict[str, Any]:  # noqa: F811
    return setup.entry.runtime_data.costs["electricity"].meters


async def _diagnostics(setup: HeatPump) -> dict[str, Any]:  # noqa: F811
    return (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"][0]["electricity_costs"]


async def test_a_day_of_the_meter(setup, hass_storage) -> None:  # noqa: F811
    """Yesterday by the meter. Nobody wrote down when hot water was heated: split like Viessmann's values."""
    hass = setup.hass
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await setup.start(TARIFF, meter(YESTERDAY))
    heating, hot_water = await changes(hass, HEATING), await changes(hass, HOT_WATER)
    assert heating[YESTERDAY.isoformat()] == pytest.approx(28.8 * 14 / 17 * 0.25, abs=1e-3)
    assert hot_water[YESTERDAY.isoformat()] == pytest.approx(28.8 * 3 / 17 * 0.25, abs=1e-3)
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(28.8 * 0.25, abs=1e-3)
    # The day before the meter began is Viessmann's.
    assert heating[(YESTERDAY - timedelta(days=1)).isoformat()] == pytest.approx(14 * 0.25)

    yesterday = _attributes(setup, "previous_day")
    assert yesterday["energy_kwh"] == 28.8
    assert (yesterday["energy_source"], yesterday["metered_days"], yesterday["estimated_days"]) == ("meter", 1, 1)
    assert yesterday["includes_heating_rod"] is False
    assert "heating_rod_kwh" not in yesterday and "price_source" not in yesterday
    month = _attributes(setup, "current_month")
    assert (month["energy_source"], month["metered_days"]) == ("mixed", 2)
    assert _attributes(setup, "previous_month")["energy_source"] == "viessmann"

    shown = (await _diagnostics(setup))["meter"]
    assert shown == {
        "since": YESTERDAY.isoformat(), "meter_of_the_heating_rod": False, "heating_rod_in_the_meter": False,
        "silent": False, "days": 2, "estimated_days": {"no_state": 2}, "charging_log_entries": shown["charging_log_entries"],
        "readable": True,
    }
    assert METER not in str(shown)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None

    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    stored = hass_storage[STORE]["data"]
    assert stored["meters"][IDENT]["days"][YESTERDAY.isoformat()]["meter"] == {
        "heating": [0.0, 0.0], "dhw": [0.0, 0.0], "unknown": [28.8, 7.2], "windows": 288, "estimated": ["no_state"],
    }
    assert stored["meters"][IDENT]["empty"] == [] and "prices" not in stored
    assert stored["charging"][IDENT]["log"]


async def test_hot_water_by_what_the_heat_pump_did(setup) -> None:  # noqa: F811
    """Ten minutes of hot water today, written down with every look at the device."""
    hass = setup.hass
    setup.more = [feature("heating.dhw.charging", {"active": {"type": "boolean", "value": False}})]
    await count(hass, METER, steady(local(TODAY, 12), local(TODAY, 12, 25)))
    await setup.start(TARIFF, meter(TODAY))
    for minute, charging in ((5, False), (10, True), (15, True), (20, False), (25, False), (30, False)):
        setup.more[0]["properties"]["active"]["value"] = charging
        await setup.poll(local(TODAY, 12, minute))
    today = _today(setup)
    assert (today.heating, today.hot_water) == (pytest.approx(0.4 * 0.25), pytest.approx(0.2 * 0.25))
    assert (today.kwh, today.metered_days, today.estimated_days) == (pytest.approx(0.6), 1, 0)
    assert (await changes(hass, HOT_WATER))[TODAY.isoformat()] == pytest.approx(0.05)
    # Yesterday is before the meter.
    assert "energy_source" in _attributes(setup, "previous_day")
    assert _attributes(setup, "previous_day")["metered_days"] == 0


async def test_stored_days_and_the_log_come_back(setup, hass_storage) -> None:  # noqa: F811
    hass = setup.hass
    setup.more = [feature("heating.dhw.charging", {"active": {"type": "boolean", "value": True}})]
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 12, 10)))
    await setup.start(TARIFF, meter(YESTERDAY))
    await setup.poll(local(TODAY, 12, 5))
    await setup.poll(local(TODAY, 12, 10))
    before = _today(setup).hot_water
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    days = hass_storage[STORE]["data"]["meters"][IDENT]["days"]
    # A closed day the recorder has forgotten since.
    days["2025-12-01"] = {"meter": {"heating": [20.0, None], "dhw": [5.0, None], "unknown": [0.0, 0.0], "windows": 288, "estimated": []}}
    await setup.restart()
    await setup.poll(local(TODAY, 12, 15))
    assert (await changes(hass, HEATING))["2025-12-01"] == pytest.approx(14 * 0.25)  # before `since`
    # Days from before the meter was entered are never counted: they are not kept either.
    assert date(2025, 12, 1) not in _meter(setup)._read[IDENT].days
    known = await get_instance(hass).async_add_executor_job(lambda: get_metadata(hass, statistic_ids={TOTAL}))
    assert known[TOTAL][1]["name"].endswith("(daily, meter)")
    assert _today(setup).hot_water >= before > 0
    log = _meter(setup).logs[IDENT]
    assert [state for _, state in log.entries][-1] is True


async def test_heating_rod_with_a_meter_of_its_own(setup) -> None:  # noqa: F811
    hass = setup.hass
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await count(hass, ROD, steady(midnight(YESTERDAY), local(TODAY, 11, 55), each=0.01))
    await setup.start(TARIFF, meter(YESTERDAY, rod_meter=ROD))
    yesterday = _attributes(setup, "previous_day")
    assert yesterday["energy_kwh"] == pytest.approx(28.8 + 2.88, abs=0.05)
    assert (yesterday["includes_heating_rod"], yesterday["heating_rod_kwh"]) == (True, 2.9)
    assert yesterday["heating_rod_cost"] == pytest.approx(2.88 * 0.25, abs=0.005)
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(31.68 * 0.25, abs=1e-3)
    assert (await _diagnostics(setup))["meter"]["meter_of_the_heating_rod"] is True


async def test_heating_rod_whose_meter_is_late(setup) -> None:  # noqa: F811
    """Nothing of the rod yet: the day is an estimate and read again, until the rod is there."""
    hass = setup.hass
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await setup.start(TARIFF, meter(YESTERDAY, rod_meter=ROD))
    yesterday = _attributes(setup, "previous_day")
    assert (yesterday["energy_kwh"], yesterday["heating_rod_kwh"], yesterday["estimated_days"]) == (28.8, 0.0, 1)
    assert (await _diagnostics(setup))["meter"]["estimated_days"] == {"no_state": 2, "not_over": 2}
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE).translation_placeholders == {"sensors": ROD}
    await count(hass, ROD, steady(midnight(YESTERDAY), local(TODAY, 12, 5), each=0.01))
    await setup.poll(local(TODAY, 12, 10))
    assert _attributes(setup, "previous_day")["heating_rod_kwh"] == 2.9
    assert (await _diagnostics(setup))["meter"]["estimated_days"] == {"no_state": 2}
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None


async def test_heating_rod_on_the_meter(setup) -> None:  # noqa: F811
    await count(setup.hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await setup.start(TARIFF, meter(YESTERDAY, rod_in_meter=True))
    yesterday = _attributes(setup, "previous_day")
    assert yesterday["includes_heating_rod"] is True and "heating_rod_kwh" not in yesterday


async def test_power_sensor(setup) -> None:  # noqa: F811
    """1.2 kW all day are 0.1 kWh in five minutes."""
    hass = setup.hass
    rows = {midnight(YESTERDAY) + step * WINDOW: 1.2 for step in range(288)}
    del rows[midnight(YESTERDAY) + 100 * WINDOW]
    await count(hass, POWER, rows, power=True)
    await setup.start(TARIFF, meter(YESTERDAY, meter=POWER))
    yesterday = _attributes(setup, "previous_day")
    # The window without a row is lost.
    assert (yesterday["energy_kwh"], yesterday["energy_source"]) == (28.7, "meter")
    assert (await _diagnostics(setup))["meter"]["estimated_days"] == {"gap": 1, "no_state": 1}


async def test_home_assistant_was_off(setup) -> None:  # noqa: F811
    """Three hours without rows yesterday: the meter counted on, the day is an estimate."""
    hass = setup.hass
    rows = steady(midnight(YESTERDAY), local(TODAY, 11, 55))
    for step in range(36):
        del rows[local(YESTERDAY, 3) + step * WINDOW]
    await count(hass, METER, rows)
    await setup.start(TARIFF, meter(YESTERDAY))
    assert _attributes(setup, "previous_day")["energy_kwh"] == 28.8
    assert (await _diagnostics(setup))["meter"]["estimated_days"] == {"gap": 1, "no_state": 2}


async def test_meter_that_stops_in_the_day(setup) -> None:  # noqa: F811
    """It counted until 10 o'clock yesterday: ten hours are not the day, Viessmann's values are, as an estimate."""
    hass = setup.hass
    before = YESTERDAY - timedelta(days=1)
    await count(hass, METER, steady(midnight(before), local(YESTERDAY, 9, 55)))
    await setup.start(TARIFF, meter(before))
    assert (await changes(hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * 0.25)
    yesterday = _attributes(setup, "previous_day")
    assert (yesterday["energy_source"], yesterday["metered_days"], yesterday["estimated_days"]) == ("viessmann", 0, 1)
    # The running day is no day of the meter either while it is silent.
    assert (_today(setup).metered_days, _today(setup).estimated_days) == (0, 1)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is not None
    # Also after a restart, where the stored days are there before the recorder was asked.
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    await setup.restart()
    assert _attributes(setup, "previous_day")["energy_source"] == "viessmann"
    assert _today(setup).metered_days == 0
    # The day before is the meter's.
    assert _meter(setup).counted(IDENT).keys() == {before}
    assert _meter(setup).days(IDENT).keys() == {before, YESTERDAY}

    # It is back and counted on in between: what it missed is spread over the gap.
    await count(hass, METER, {local(TODAY, 12): 50.0 + 0.1 * 12 * 60})
    await setup.poll(local(TODAY, 12, 10))
    yesterday = _attributes(setup, "previous_day")
    assert (yesterday["energy_source"], yesterday["energy_kwh"]) == ("meter", pytest.approx(28.8, abs=0.15))
    assert _today(setup).metered_days == 1


async def test_another_meter_then_another_price(setup) -> None:  # noqa: F811
    """The new sensor has nothing of yesterday: what the old one counted stays, also when the day is priced again."""
    hass = setup.hass
    show(setup, local(YESTERDAY, 0) - timedelta(days=1), 0.2)
    await settle(hass)
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55), 0.2))
    await count(hass, ROD, steady(midnight(YESTERDAY), local(TODAY, 11, 55), 0.01))
    await count(hass, "sensor.test_new", steady(local(TODAY, 6), local(TODAY, 11, 55)))
    await setup.start(tariff("2025-01-01", 0.2), dynamic("2025-11-16", 0.25), meter(YESTERDAY, rod_meter=ROD))
    stored = _meter(setup).days(IDENT)[YESTERDAY]
    assert (stored.meter.windows, stored.rod.windows) == (288, 288)

    changed = {"device": IDENT, "meter": "sensor.test_new", "rod_meter": "sensor.test_new_rod", "since": YESTERDAY.isoformat()}
    hass.config_entries.async_update_subentry(setup.entry, setup.entry.subentries["the_meter"], data=changed)
    await settle(hass)
    subentry = setup.entry.subentries["power_2025-11-16"]
    hass.config_entries.async_update_subentry(
        setup.entry, subentry, data={"valid_from": "2025-11-16", "price": 0.3, "price_entity": "sensor.test_price"}
    )
    await settle(hass)
    await setup.poll(local(TODAY, 12, 10))
    kept = _meter(setup).days(IDENT)[YESTERDAY]
    assert (kept.meter.windows, kept.rod.windows) == (288, 288)
    assert kept.meter.kwh == pytest.approx(stored.meter.kwh)
    # Priced again from the sensors that counted it, at the tariff of now.
    assert (kept.counted_by, kept.rod_by, kept.priced_by) == (METER, ROD, "sensor.test_price@0.3")
    assert _attributes(setup, "previous_day")["price_source"] == "sensor"
    # And with every further price, also after the day is settled.
    for replacement, minute in ((0.35, 20), (0.4, 30)):
        hass.config_entries.async_update_subentry(
            setup.entry,
            setup.entry.subentries["power_2025-11-16"],
            data={"valid_from": "2025-11-16", "price": replacement, "price_entity": "sensor.test_price"},
        )
        await settle(hass)
        await setup.poll(local(TODAY, 12, minute))
        assert _meter(setup).days(IDENT)[YESTERDAY].priced_by == f"sensor.test_price@{replacement:g}"
        assert _meter(setup).days(IDENT)[YESTERDAY].meter.windows == 288
    assert _attributes(setup, "previous_day")["energy_kwh"] == pytest.approx(288 * 0.21, abs=0.05)
    # Not asked for again with every look.
    with patch("custom_components.vicare_extras.meter_book.statistics_during_period") as asked:
        await setup.poll(local(TODAY, 12, 40))
    assert asked.call_args_list
    assert all(call.args[1] >= dt_util.as_utc(midnight(TODAY)) - timedelta(days=1) for call in asked.call_args_list)


async def test_meter_that_is_gone(setup) -> None:  # noqa: F811
    """No statistics: the days stay Viessmann's, as an estimate, and a repair says so. Then it is back."""
    hass = setup.hass
    await setup.start(TARIFF, meter(YESTERDAY))
    assert (await changes(hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * 0.25)
    yesterday = _attributes(setup, "previous_day")
    assert (yesterday["energy_source"], yesterday["metered_days"], yesterday["estimated_days"]) == ("viessmann", 0, 1)
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE)
    assert issue is not None and issue.translation_placeholders == {"sensors": METER}
    assert (await _diagnostics(setup))["meter"]["silent"] is True

    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 12)))
    await setup.poll(local(TODAY, 12, 10))
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None
    assert _attributes(setup, "previous_day")["energy_source"] == "meter"

    # Nothing new for more than three hours.
    await setup.poll(local(TODAY, 16))
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is not None
    hass.config_entries.async_remove_subentry(setup.entry, "the_meter")
    await settle(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None
    assert "energy_source" not in _attributes(setup, "previous_day")
    assert (await changes(hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * 0.25)


async def test_meter_and_a_price_from_a_sensor(setup, hass_storage) -> None:  # noqa: F811
    """Both in one file; the day of the meter at the average price of the day."""
    hass = setup.hass
    show(setup, midnight(YESTERDAY), 0.4)
    await settle(hass)
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await setup.start(tariff("2025-01-01", 0.2), dynamic("2025-11-16", 0.25), meter(YESTERDAY))
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(28.8 * 0.4, abs=1e-3)
    yesterday = _attributes(setup, "previous_day")
    assert (yesterday["energy_source"], yesterday["price_source"]) == ("meter", "sensor")
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    assert {"prices", "meters", "charging"} <= hass_storage[STORE]["data"].keys()


def _uneven() -> dict[datetime, float]:
    """0.1 kWh per five minutes until noon yesterday, 0.3 after: 14.4 and 43.2 kWh."""
    rows = steady(midnight(YESTERDAY), local(YESTERDAY, 11, 55))
    return rows | steady(local(YESTERDAY, 12), local(TODAY, 11, 55), each=0.3, start=max(rows.values()))


async def test_each_five_minutes_at_their_price(setup, hass_storage) -> None:  # noqa: F811
    """0.20 until noon, 0.40 after, and most is used after: more than the average of the day says."""
    hass = setup.hass
    show(setup, midnight(YESTERDAY), 0.2)
    show(setup, local(YESTERDAY, 12), 0.4)
    await settle(hass)
    await count(hass, METER, _uneven())
    await setup.start(tariff("2025-01-01", 0.2), dynamic("2025-11-16", 0.25), meter(YESTERDAY))
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(14.4 * 0.2 + 43.2 * 0.4, abs=1e-3)
    assert (await changes(hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(20.16 * 14 / 17, abs=1e-3)
    yesterday = _attributes(setup, "previous_day")
    assert (yesterday["energy_kwh"], yesterday["price_source"], yesterday["energy_source"]) == (57.6, "sensor", "meter")
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    assert hass_storage[STORE]["data"]["meters"][IDENT]["days"][YESTERDAY.isoformat()]["priced_by"] == "sensor.test_price@0.25"

    # A fixed price again: the quantities of the meter at that price.
    await setup.restart()
    subentry = setup.entry.subentries["power_2025-11-16"]
    hass.config_entries.async_update_subentry(setup.entry, subentry, data={"valid_from": "2025-11-16", "price": 0.5})
    await settle(hass)
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(57.6 * 0.5, abs=1e-3)

    # Another sensor: the day is priced again from what the recorder has of it.
    show(setup, local(TODAY, 12, 1), 0.1, sensor="sensor.other")
    await settle(hass)
    hass.config_entries.async_update_subentry(
        setup.entry, subentry, data={"valid_from": "2025-11-16", "price": 0.5, "price_entity": "sensor.other"}
    )
    await settle(hass)
    await setup.poll(local(TODAY, 12, 10))
    # It had no price yesterday: the replacement price, an estimate.
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(57.6 * 0.5, abs=1e-3)
    shown = (await _diagnostics(setup))["meter"]
    assert shown["estimated_days"]["no_price"] == 2
    assert _meter(setup).days(IDENT)[YESTERDAY].priced_by == "sensor.other@0.5"
    # Another replacement price: the hours without a price are priced again.
    hass.config_entries.async_update_subentry(
        setup.entry, subentry, data={"valid_from": "2025-11-16", "price": 0.3, "price_entity": "sensor.other"}
    )
    await settle(hass)
    await setup.poll(local(TODAY, 12, 20))
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(57.6 * 0.3, abs=1e-3)


async def test_exact_day_with_a_price_from_a_sensor(setup) -> None:  # noqa: F811
    """The meter, the log of hot water and the price of every five minutes: no estimate."""
    hass = setup.hass
    setup.more = [feature("heating.dhw.charging", {"active": {"type": "boolean", "value": False}})]
    show(setup, local(YESTERDAY, 20), 0.2)
    await settle(hass)
    await count(hass, METER, steady(local(TODAY, 12), local(TODAY, 12, 25)))
    await setup.start(tariff("2025-01-01", 0.2), dynamic("2025-11-16", 0.25), meter(TODAY))
    for minute, charging, price in ((5, False, 0.2), (10, True, 0.6), (15, True, 0.6), (20, False, 0.6), (25, False, 0.6), (30, False, 0.6)):
        if minute == 10:
            show(setup, local(TODAY, 12, 10), price)
            await settle(hass)
        setup.more[0]["properties"]["active"]["value"] = charging
        await setup.poll(local(TODAY, 12, minute))
    today = _today(setup)
    # Heating 12:00 to 12:10 at 0.20 and 12:20 to 12:30 at 0.60, hot water in between at 0.60.
    assert (today.heating, today.hot_water) == (pytest.approx(0.2 * 0.2 + 0.2 * 0.6), pytest.approx(0.2 * 0.6))
    assert (today.estimated_days, today.sensor_price_days, today.metered_days) == (0, 1, 1)


async def test_file_that_cannot_be_read(setup, hass_storage, caplog) -> None:  # noqa: F811
    hass_storage[STORE] = {
        "version": 1, "minor_version": 1, "key": STORE, "data": {"meters": {IDENT: {"days": "?"}}, "charging": {}},
    }
    await count(setup.hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await setup.start(TARIFF, meter(YESTERDAY))
    assert "The stored electricity prices and meter values cannot be read" in caplog.text
    assert _attributes(setup, "previous_day")["energy_source"] == "viessmann"
    assert (await _diagnostics(setup))["meter"]["readable"] is False
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    assert hass_storage[STORE]["data"]["meters"] == {IDENT: {"days": "?"}}


# ---------------------------------------------------------------------- the form


async def _open(setup: HeatPump, **context: Any):  # noqa: F811
    return await setup.hass.config_entries.subentries.async_init(
        (setup.entry.entry_id, SUBENTRY_ELECTRICITY_METER), context={"source": "user", **context}
    )


async def test_meter_in_the_form(setup) -> None:  # noqa: F811
    hass, flow = setup.hass, setup.hass.config_entries.subentries
    energy = {"unit_of_measurement": "kWh", "state_class": "total_increasing"}
    hass.states.async_set(METER, "50", energy)
    hass.states.async_set(ROD, "5", {"unit_of_measurement": "Wh", "state_class": "total"})
    hass.states.async_set(POWER, "400", {"unit_of_measurement": "W", "state_class": "measurement"})
    hass.states.async_set("sensor.test_warm", "40", {"unit_of_measurement": "°C", "state_class": "measurement"})
    hass.states.async_set("sensor.test_plain", "40", {"unit_of_measurement": "kWh"})
    await setup.start(TARIFF)
    result = await _open(setup)
    assert result["type"] is FlowResultType.FORM
    assert [str(key) for key in result["data_schema"].schema] == ["device", "meter", "rod_meter", "rod_in_meter"]

    for entered, errors in (
        ({"meter": "sensor.test_nothing"}, {"meter": "meter_missing"}),
        ({"meter": "sensor.test_warm"}, {"meter": "meter_unit"}),
        ({"meter": "sensor.test_plain"}, {"meter": "meter_no_statistics"}),
        ({"meter": METER, "rod_meter": METER}, {"rod_meter": "rod_is_the_meter"}),
        ({"meter": METER, "rod_meter": ROD, "rod_in_meter": True}, {"rod_in_meter": "rod_twice"}),
        ({"meter": METER, "rod_meter": "sensor.test_warm"}, {"rod_meter": "meter_unit"}),
    ):
        result = await flow.async_configure(result["flow_id"], {"device": IDENT, **entered})
        assert result["errors"] == errors, entered
    result = await flow.async_configure(result["flow_id"], {"device": IDENT, "meter": POWER, "rod_meter": ROD, "rod_in_meter": False})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    subentry, = (s for s in setup.entry.subentries.values() if s.subentry_type == SUBENTRY_ELECTRICITY_METER)
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    assert dict(subentry.data) == {"device": IDENT, "meter": POWER, "rod_meter": ROD, "since": tomorrow}
    assert (subentry.unique_id, subentry.title) == (f"electricity_meter_{IDENT}", "E3 Vitodens 200")
    assert _meter(setup).meters[IDENT].rod_meter == ROD

    # One meter per device.
    result = await _open(setup)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "every_device_has_a_meter")

    # Two days later the heating rod goes: the meter still counts from its first day.
    await setup.poll(local(TODAY + timedelta(days=2)))
    result = await _open(setup, source="reconfigure", subentry_id=subentry.subentry_id)
    assert result["step_id"] == "reconfigure"
    result = await flow.async_configure(result["flow_id"], {"device": IDENT, "meter": POWER, "rod_in_meter": True})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reconfigure_successful")
    await settle(hass)
    subentry = setup.entry.subentries[subentry.subentry_id]
    assert dict(subentry.data) == {"device": IDENT, "meter": POWER, "rod_in_meter": True, "since": tomorrow}
    # Another sensor for the same device goes on: the days counted so far stay.
    result = await _open(setup, source="reconfigure", subentry_id=subentry.subentry_id)
    result = await flow.async_configure(result["flow_id"], {"device": IDENT, "meter": METER})
    await settle(hass)
    assert dict(setup.entry.subentries[subentry.subentry_id].data) == {"device": IDENT, "meter": METER, "since": tomorrow}


async def test_form_without_a_device(setup) -> None:  # noqa: F811
    """An older heat pump can have a meter; a device without current data cannot."""
    await setup.start()
    setup.boiler.report([feature("heating.compressors.0", {"active": num(1)})], dt_util.now())
    await setup.entry.runtime_data.async_refresh()
    result = await _open(setup)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "user")
    setup.move_to(local(TODAY + timedelta(days=1)))
    await setup.entry.runtime_data.async_refresh()
    result = await _open(setup)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_current_data")
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    result = await _open(setup)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "entry_not_loaded")


async def test_meter_that_was_removed(setup, hass_storage) -> None:  # noqa: F811
    """What it counted and the log of the device go: nothing counts them again."""
    hass = setup.hass
    show(setup, local(YESTERDAY, 0) - timedelta(days=1), 0.2)
    await settle(hass)
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await setup.start(tariff("2025-01-01", 0.2), dynamic("2025-11-16", 0.25), meter(YESTERDAY))
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    stored = hass_storage[STORE]["data"]
    assert YESTERDAY.isoformat() in stored["meters"][IDENT]["days"]
    # Of a device that has no meter any more, next to the one that has.
    stored["meters"]["another"], stored["charging"]["another"] = stored["meters"][IDENT], stored["charging"][IDENT]
    await setup.restart()
    assert (_meter(setup)._read.keys(), _meter(setup).logs.keys()) == ({IDENT}, {IDENT})

    hass.config_entries.async_remove_subentry(setup.entry, "the_meter")
    await settle(hass)
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    assert hass_storage[STORE]["data"].keys() == {"prices"}


# ------------------------------------------------- a heat pump that reports no electricity
def _older(setup: HeatPump) -> None:  # noqa: F811
    """The device says what it does, and nothing about its electricity."""
    setup.features = lambda now: [feature("heating.compressors.0", {"active": num(1)}), *setup.more]


async def test_older_heat_pump_gets_a_meter_and_a_tariff(setup) -> None:  # noqa: F811
    """Without a meter there is nothing to price, as before. With one, the tariff can be added."""
    hass, flow = setup.hass, setup.hass.config_entries.subentries
    _older(setup)
    hass.states.async_set(METER, "50", {"unit_of_measurement": "kWh", "state_class": "total_increasing"})
    await setup.start()
    tariff_flow = (setup.entry.entry_id, SUBENTRY_ELECTRICITY_TARIFF)
    result = await flow.async_init(tariff_flow, context={"source": "user"})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_electricity_device")
    assert _electricity(hass, setup.entry, setup.entry.runtime_data) is None
    assert entity_id(hass, "electricity_cost_previous_day") is None

    result = await _open(setup)
    assert result["type"] is FlowResultType.FORM
    result = await flow.async_configure(result["flow_id"], {"device": IDENT, "meter": METER})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    # No tariff yet: no costs, but the page offers to add one.
    assert "electricity" not in setup.entry.runtime_data.costs
    page = _electricity(hass, setup.entry, setup.entry.runtime_data)
    assert (page["units"], page["tariffs"], len(page["without_gas"]), len(page["meters"])) == (["kWh"], [], 1, 1)

    result = await flow.async_init(tariff_flow, context={"source": "user"})
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "user")
    result = await flow.async_configure(result["flow_id"], {"valid_from": "2025-01-01", "price": 0.25})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    await setup.poll(local(TODAY, 12, 5))
    # The meter counts from tomorrow on: the sensors are there, without a value.
    assert setup.state("electricity_cost_previous_day").state == "unknown"
    assert setup.state("electricity_cost_current_month").state == "unknown"
    device = setup.entry.runtime_data.costs["electricity"].diary.devices[IDENT]
    assert (device.unit, device.uses_total, any(device.circuits.values())) == ("kWh", False, False)


async def test_costs_of_an_older_heat_pump(setup, hass_storage) -> None:  # noqa: F811
    """Only the meter knows what it used: no costs before its first day, all of it after."""
    hass = setup.hass
    _older(setup)
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await setup.start(TARIFF, meter(YESTERDAY))
    total, heating = await changes(hass, TOTAL), await changes(hass, HEATING)
    assert total[YESTERDAY.isoformat()] == pytest.approx(28.8 * 0.25, abs=1e-3)
    # Nobody wrote down when hot water was heated, and Viessmann has no values to split by.
    assert heating[YESTERDAY.isoformat()] == pytest.approx(28.8 * 0.25, abs=1e-3)
    assert (YESTERDAY - timedelta(days=1)).isoformat() not in total
    assert min(total) == YESTERDAY.isoformat()

    assert setup.state("electricity_cost_previous_day").state == "7.2"
    yesterday = _attributes(setup, "previous_day")
    assert (yesterday["energy_kwh"], yesterday["heating_cost"], yesterday["hot_water_cost"]) == (28.8, None, None)
    assert (yesterday["energy_source"], yesterday["metered_days"], yesterday["missing_days"]) == ("meter", 1, 0)
    month = _attributes(setup, "current_month")
    assert (month["energy_source"], month["metered_days"]) == ("meter", 2)
    assert setup.state("electricity_cost_previous_month").state == "unknown"

    shown = await _diagnostics(setup)
    assert (shown["unit"], shown["meter"]["days"]) == ("kWh", 2)
    assert {circuit["first_day"] for circuit in shown["circuits"].values()} == {None}
    page = _electricity(hass, setup.entry, setup.entry.runtime_data)
    assert len(page["devices"]) == 1 and page["devices"][0]["summary"]["previous_day"]["cost"] == 7.2
    assert (page["tariffs"][0]["cost"], page["tariffs"][0]["days"]) == (7.2, 1)

    # The diary of such a device comes back, and nothing is written twice.
    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    assert hass_storage["vicare_extras.extras_entry.electricity_diary"]["data"]["devices"][IDENT]["unit"] == "kWh"
    assert await hass.config_entries.async_setup(setup.entry.entry_id)
    await settle(hass)
    await setup.poll(local(TODAY, 12, 5))
    assert setup.state("electricity_cost_previous_day").state == "7.2"
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(7.2, abs=1e-3)


async def test_hot_water_of_an_older_heat_pump(setup) -> None:  # noqa: F811
    """It still says when it heats hot water: the meter is split by that."""
    hass = setup.hass
    _older(setup)
    setup.more = [feature("heating.dhw.charging", {"active": {"type": "boolean", "value": False}})]
    await count(hass, METER, steady(local(TODAY, 12), local(TODAY, 12, 25)))
    await setup.start(TARIFF, meter(TODAY))
    for minute, charging in ((5, False), (10, True), (15, True), (20, False), (25, False), (30, False)):
        setup.more[0]["properties"]["active"]["value"] = charging
        await setup.poll(local(TODAY, 12, minute))
    today = _today(setup)
    assert (today.heating, today.hot_water) == (pytest.approx(0.4 * 0.25), pytest.approx(0.2 * 0.25))
    assert (today.kwh, today.metered_days, today.estimated_days) == (pytest.approx(0.6), 1, 0)
    month = _attributes(setup, "current_month")
    assert (month["heating_cost"], month["hot_water_cost"]) == (0.1, 0.05)


@pytest.mark.parametrize("older", [False, True])
@pytest.mark.parametrize("after", [False, True])
async def test_fetch_that_failed(setup, older, after) -> None:  # noqa: F811
    """No data for five minutes: bridged if the same was going on after them. The total is the same either way."""
    hass = setup.hass
    if older:
        _older(setup)
    setup.more = [feature("heating.dhw.charging", {"active": {"type": "boolean", "value": False}})]
    await count(hass, METER, steady(local(TODAY, 12), local(TODAY, 12, 25)))
    await setup.start(TARIFF, meter(TODAY))
    await setup.poll(local(TODAY, 12, 5))
    await setup.poll(local(TODAY, 12, 10))
    setup.boiler.core.last_update_success = False
    setup.boiler.devices[0].api.service._cache = {"data": []}
    await setup.poll(local(TODAY, 12, 12), report=False)
    setup.boiler.core.last_update_success = True
    setup.more[0]["properties"]["active"]["value"] = after
    for minute in (15, 20, 25, 30):
        await setup.poll(local(TODAY, 12, minute))
    assert [state for _, state in _meter(setup).logs[IDENT].entries][-3:] == [False, None, after]
    counted, today = _meter(setup).days(IDENT)[TODAY], _today(setup)
    assert (counted.reasons, today.estimated_days) == (({"no_state"}, 1) if after else (set(), 0))
    assert counted.meter.unknown.kwh == pytest.approx(0.1 if after else 0.0, abs=2e-3)
    assert (today.kwh, today.heating + today.hot_water) == (pytest.approx(0.6), pytest.approx(0.6 * 0.25))
    # The unknown part is split like Viessmann's 14 and 3 kWh, and heating without them.
    unknown = 0.0 if older else 0.1 * 3 / 17
    assert today.hot_water == pytest.approx((0.3 + unknown) * 0.25 if after else 0.0)


async def test_older_heat_pump_whose_meter_was_removed(setup) -> None:  # noqa: F811
    """Its cost sensors go with the meter. What its days cost stays in the statistics: nothing could work it out again."""
    hass = setup.hass
    _older(setup)
    await count(hass, METER, steady(midnight(YESTERDAY), local(TODAY, 11, 55)))
    await setup.start(TARIFF, meter(YESTERDAY))
    assert setup.state("electricity_cost_previous_day").state == "7.2"
    # While the meter counts, the diary keeps closed days only: the running day may not be the meter's in the end.
    assert set(setup.entry.runtime_data.costs["electricity"].diary.devices[IDENT].kept["total"]) == {YESTERDAY}
    before = {sid: await changes(hass, sid) for sid in (TOTAL, HEATING)}
    assert before[TOTAL] == {YESTERDAY.isoformat(): pytest.approx(7.2), TODAY.isoformat(): pytest.approx(3.6)}
    hass.config_entries.async_remove_subentry(setup.entry, "the_meter")
    await settle(hass)
    await setup.poll(local(TODAY, 12, 5))
    assert entity_id(hass, "electricity_cost_previous_day") is None
    await setup.poll(local(TODAY + timedelta(days=1), 12))
    for sid in (TOTAL, HEATING):
        assert (await changes(hass, sid))[YESTERDAY.isoformat()] == pytest.approx(7.2)
    kept = setup.entry.runtime_data.costs["electricity"].diary.devices[IDENT].kept
    assert kept["total"][YESTERDAY] == kept["heating"][YESTERDAY] == pytest.approx(7.2)
