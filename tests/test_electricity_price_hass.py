"""An electricity tariff with its price from a sensor, against a real recorder (needs the test harness).

The numbers are invented. The heat pump uses 14 kWh a day for heating and 3 kWh
for hot water. Until 15 November a kWh costs 0.20; from 16 November the price
comes from `sensor.test_price`, with 0.25 as the replacement price.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.db_schema import RecorderRuns
from homeassistant.components.recorder.util import session_scope
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.vicare_extras.const import SUBENTRY_ELECTRICITY_TARIFF
from custom_components.vicare_extras.electricity_file import ElectricityFile
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics
from custom_components.vicare_extras.price_book import day_start

from .gas_setup import IDENT, changes, local, settle
from .test_electricity_costs_hass import (  # noqa: F401 - fixtures
    DIARY,
    HEATING,
    TOTAL,
    HeatPump,
    _open,
    setup,
    tariff,
)
from .test_gas_tracker_hass import TODAY, _quiet_database  # noqa: F401 - fixtures

SENSOR = "sensor.test_price"
STORE = "vicare_extras.extras_entry.electricity_meter"
YESTERDAY, BEFORE = TODAY - timedelta(days=1), TODAY - timedelta(days=2)


def dynamic(valid_from: str, replacement: float, sensor: str = SENSOR) -> dict[str, Any]:
    new = tariff(valid_from, replacement)
    new["data"]["price_entity"] = sensor
    return new


TARIFFS = (tariff("2025-01-01", 0.2), dynamic("2025-11-16", 0.25))


def show(setup: HeatPump, when: datetime, price: Any, unit: str | None = "EUR/kWh", sensor: str = SENSOR) -> None:  # noqa: F811
    """The sensor changes at `when`."""
    setup.freezer.move_to(when)
    setup.hass.states.async_set(sensor, str(price), {"unit_of_measurement": unit} if unit else {})


async def _prices(setup: HeatPump) -> None:  # noqa: F811
    """0.20 the day before yesterday, 0.20 and from noon 0.40 yesterday, 0.30 today."""
    show(setup, local(BEFORE, 0), 0.2)
    show(setup, local(YESTERDAY, 12), 0.4)
    show(setup, local(TODAY, 0), 0.3)
    await settle(setup.hass)


def _attributes(setup: HeatPump, key: str) -> dict[str, Any]:  # noqa: F811
    return setup.state(f"electricity_cost_{key}").attributes


async def test_costs_at_the_average_price_of_each_day(setup, hass_storage) -> None:  # noqa: F811
    hass = setup.hass
    await _prices(setup)
    await setup.start(*TARIFFS)
    heating = await changes(hass, HEATING)
    # Nothing of the sensor: the replacement price.
    assert heating[(BEFORE - timedelta(days=1)).isoformat()] == pytest.approx(14 * 0.25)
    assert heating[BEFORE.isoformat()] == pytest.approx(14 * 0.2)
    assert heating[YESTERDAY.isoformat()] == pytest.approx(14 * 0.3)
    assert heating[TODAY.isoformat()] == pytest.approx(1.4 * 0.3)
    assert (await changes(hass, TOTAL))[YESTERDAY.isoformat()] == pytest.approx(17 * 0.3)

    day = _attributes(setup, "previous_day")
    assert (setup.state("electricity_cost_previous_day").state, day["price_source"], day["estimated_days"]) == ("5.1", "sensor", 1)
    # Every day since 16 November is an estimate; three of them have a price of the sensor.
    assert (_attributes(setup, "current_month")["price_source"], _attributes(setup, "current_month")["estimated_days"]) == ("mixed", 10)
    assert (_attributes(setup, "previous_month")["price_source"], _attributes(setup, "previous_month")["estimated_days"]) == ("fixed", 30)

    devices = (await async_get_config_entry_diagnostics(hass, setup.entry))["devices"]
    assert devices[0]["electricity_costs"]["price_sensors"] == {
        "tariffs": 1, "sensors": 1, "days_with_a_price": 3, "days_not_all_day": 0, "readable": True,
    }
    assert SENSOR not in str(devices[0]["electricity_costs"])

    # The price goes up in the afternoon: the recorder is asked every five minutes at most.
    await setup.poll(local(TODAY, 12, 28))
    show(setup, local(TODAY, 12, 30), 0.5)
    await settle(hass)
    await setup.poll(local(TODAY, 12, 31))
    assert (await changes(hass, HEATING))[TODAY.isoformat()] == pytest.approx(1.4 * 0.3)
    await setup.poll(local(TODAY, 18))
    assert (await changes(hass, HEATING))[TODAY.isoformat()] == pytest.approx(14 * 18 / 25 * (12.5 * 0.3 + 5.5 * 0.5) / 18, abs=1e-3)

    assert await hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(hass)
    stored = hass_storage[STORE]["data"]["prices"][SENSOR]
    # The days the costs ask for before the first price: read once, then left alone.
    assert stored["empty"] == ["2025-11-30", *(f"2025-12-{day:02d}" for day in range(1, 8))]
    assert stored["days"][BEFORE.isoformat()] == [0.2, 1.0]
    assert stored["days"][YESTERDAY.isoformat()] == [0.3, 1.0]
    assert list(stored["days"]) == [day.isoformat() for day in (BEFORE, YESTERDAY, TODAY)]


async def test_stored_prices_outlast_the_recorder(setup, hass_storage) -> None:  # noqa: F811
    """A day the recorder has forgotten keeps its price, and nothing is asked for it again."""
    long_ago = date(2025, 11, 20)
    await _prices(setup)
    hass_storage[STORE] = {
        "version": 1, "minor_version": 1, "key": STORE,
        "data": {
            "something_newer": {"kept": True},
            "prices": {
                SENSOR: {
                    "read": local(BEFORE, 0, 20).isoformat(), "empty": ["2025-12-06"],
                    "days": {long_ago.isoformat(): [0.5, 1.0], (BEFORE - timedelta(days=1)).isoformat(): [0.1, 0.5]},
                },
                "sensor.gone": {"read": local(BEFORE, 0, 20).isoformat(), "empty": [], "days": {"2025-11-17": [9.0, 1.0]}},
            },
        },
    }
    await setup.start(*TARIFFS)
    heating = await changes(setup.hass, HEATING)
    assert heating[long_ago.isoformat()] == pytest.approx(12 * 0.5)
    assert heating["2025-11-17"] == pytest.approx(12 * 0.25)
    # Half a day at 0.10, the other half at the replacement price; final, so not read again.
    assert heating[(BEFORE - timedelta(days=1)).isoformat()] == pytest.approx(14 * (0.05 + 0.125))
    assert heating[YESTERDAY.isoformat()] == pytest.approx(14 * 0.3)
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    data = hass_storage[STORE]["data"]
    assert data["something_newer"] == {"kept": True}
    assert data["prices"]["sensor.gone"]["days"] == {"2025-11-17": [9.0, 1.0]}
    assert data["prices"][SENSOR]["days"][long_ago.isoformat()] == [0.5, 1.0]


async def test_day_that_only_now_belongs_to_the_sensor(setup, hass_storage) -> None:  # noqa: F811
    """A tariff moved to an earlier start: the days in between were never read, although later ones were."""
    await _prices(setup)
    hass_storage[STORE] = {
        "version": 1, "minor_version": 1, "key": STORE,
        "data": {"prices": {SENSOR: {"read": local(TODAY, 0, 20).isoformat(), "empty": ["2025-12-01"], "days": {YESTERDAY.isoformat(): [0.3, 1.0]}}}},
    }
    await setup.start(*TARIFFS)
    heating = await changes(setup.hass, HEATING)
    assert heating[BEFORE.isoformat()] == pytest.approx(14 * 0.2)
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    stored = hass_storage[STORE]["data"]["prices"][SENSOR]
    assert BEFORE.isoformat() in stored["days"]
    assert "2025-12-01" in stored["empty"] and "2025-12-02" in stored["empty"]


async def test_sensor_that_does_not_exist(setup, caplog) -> None:  # noqa: F811
    """Renamed or removed: the replacement price counts, and the log says why, once."""
    await setup.start(tariff("2025-01-01", 0.2), dynamic("2025-11-16", 0.25, "sensor.renamed_away"))
    assert (await changes(setup.hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * 0.25)
    await setup.poll(local(TODAY, 12))
    await setup.poll(local(TODAY, 18))
    assert caplog.text.count("The price sensor sensor.renamed_away of an electricity tariff does not exist") == 1


async def test_file_is_saved_once_and_not_after_the_stop(hass, hass_storage) -> None:
    """Every change asking for a later save would move the save away for good."""
    file = ElectricityFile(hass, "an_entry")
    await file.async_load()
    file.keep("prices", lambda: {"kept": 1})
    with patch.object(Store, "async_delay_save", autospec=True) as delayed:
        file.changed()
        file.changed()
        assert delayed.call_count == 1
        assert delayed.call_args.args[1]() == {"prices": {"kept": 1}}
        file.changed()
        assert delayed.call_count == 2
        await file.async_stop()
        assert hass_storage["vicare_extras.an_entry.electricity_meter"]["data"] == {"prices": {"kept": 1}}
        file.keep("prices", lambda: {"kept": 2})
        file.changed()
        await file.async_stop()
        assert delayed.call_count == 2
    assert hass_storage["vicare_extras.an_entry.electricity_meter"]["data"] == {"prices": {"kept": 1}}


@pytest.mark.parametrize("crash", [False, True])
async def test_home_assistant_was_off_yesterday(setup, crash: bool) -> None:  # noqa: F811
    """Off from 2 to 14 o'clock: the 0.20 go on until 4, then the replacement price until the sensor is back.

    After a crash the run ends where the next one starts; the last state written says when it went off.
    """
    hass = setup.hass
    stopped, restarted = dt_util.as_utc(local(YESTERDAY, 2)), dt_util.as_utc(local(YESTERDAY, 14))
    first = {"end": restarted, "closed_incorrect": True} if crash else {"end": stopped}
    show(setup, local(BEFORE, 0), 0.2)
    setup.freezer.move_to(stopped)
    hass.states.async_set("sensor.test_something_else", "1")
    show(setup, local(YESTERDAY, 14, 1), 0.4)
    await settle(hass)

    def _runs() -> None:
        # Before the run of this test, which stays as it is.
        with session_scope(hass=hass) as session:
            running = session.query(RecorderRuns).order_by(RecorderRuns.start.desc()).first()
            session.add(RecorderRuns(start=dt_util.as_utc(local(BEFORE, 0)) - timedelta(days=1), **first))
            session.add(RecorderRuns(start=dt_util.as_utc(local(YESTERDAY, 14)), end=running.start))

    await get_instance(hass).async_add_executor_job(_runs)
    await setup.start(*TARIFFS)
    # 4 hours at 0.20 and 10 at 0.40 (less the minute); the other 10 at the replacement price 0.25.
    mean = (4 * 0.2 + (10 - 1 / 60) * 0.4 + (10 + 1 / 60) * 0.25) / 24
    assert (await changes(hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * mean, abs=1e-3)


async def test_sensor_without_a_value(setup) -> None:  # noqa: F811
    """Unavailable from 6:00 to 18:00 yesterday: 0.20 until 8:00, then the replacement price."""
    show(setup, local(BEFORE, 0), 0.2)
    show(setup, local(YESTERDAY, 6), "unavailable")
    show(setup, local(YESTERDAY, 7), "unknown")
    show(setup, local(YESTERDAY, 18), 0.4)
    show(setup, local(TODAY, 3), "no number")
    await settle(setup.hass)
    await setup.start(*TARIFFS)
    heating = await changes(setup.hass, HEATING)
    assert heating[YESTERDAY.isoformat()] == pytest.approx(14 * (8 * 0.2 + 10 * 0.25 + 6 * 0.4) / 24, abs=1e-3)
    # Today 0.40 until 5:00, nothing since.
    assert heating[TODAY.isoformat()] == pytest.approx(1.4 * (5 * 0.4 + 7 * 0.25) / 12, abs=1e-3)
    devices = (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"]
    assert devices[0]["electricity_costs"]["price_sensors"]["days_not_all_day"] == 2


async def test_price_per_mwh_in_francs(setup) -> None:  # noqa: F811
    setup.hass.config.currency = "CHF"
    show(setup, local(BEFORE, 0), 300.0, "CHF/MWh")
    # Not a price in francs: no value.
    show(setup, local(YESTERDAY, 0), 0.9, "EUR/kWh")
    await settle(setup.hass)
    await setup.start(*TARIFFS)
    heating = await changes(setup.hass, HEATING)
    assert heating[BEFORE.isoformat()] == pytest.approx(14 * 0.3)
    assert heating[YESTERDAY.isoformat()] == pytest.approx(14 * (2 * 0.3 + 22 * 0.25) / 24, abs=1e-3)
    assert setup.state("electricity_cost_previous_day").attributes["unit_of_measurement"] == "CHF"


async def test_tariff_that_begins_next_year(setup, hass_storage) -> None:  # noqa: F811
    """Entered ahead of time: nothing is read or stored until its first day."""
    show(setup, local(BEFORE, 0), 0.2)
    show(setup, local(YESTERDAY, 0), "nan")
    await settle(setup.hass)
    await setup.start(tariff("2025-01-01", 0.2), dynamic("2026-01-01", 0.25))
    assert (await changes(setup.hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * 0.2)
    assert _attributes(setup, "previous_day")["price_source"] == "fixed"
    assert _attributes(setup, "previous_day")["estimated_days"] == 0
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(setup.hass)
    assert STORE not in hass_storage
    # On its first day the price is there: 0.20 until 2:00 on 9 December, nothing since.
    assert await setup.hass.config_entries.async_setup(setup.entry.entry_id)
    await settle(setup.hass)
    subentry = setup.entry.subentries["power_2026-01-01"]
    setup.hass.config_entries.async_update_subentry(
        setup.entry, subentry, data={**subentry.data, "valid_from": YESTERDAY.isoformat()}
    )
    await settle(setup.hass)
    assert (await changes(setup.hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * (2 * 0.2 + 22 * 0.25) / 24, abs=1e-3)


async def test_file_that_cannot_be_read(setup, hass_storage, caplog) -> None:  # noqa: F811
    """From a later release: left as it is, and the replacement price counts."""
    await _prices(setup)
    hass_storage[STORE] = {"version": 2, "minor_version": 1, "key": STORE, "data": {"prices": "new"}}
    await setup.start(*TARIFFS)
    assert "The stored electricity prices and meter values cannot be read" in caplog.text
    assert (await changes(setup.hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * 0.25)
    assert _attributes(setup, "previous_day")["price_source"] == "fixed"
    devices = (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"]
    assert devices[0]["electricity_costs"]["price_sensors"]["readable"] is False
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    assert hass_storage[STORE]["data"] == {"prices": "new"}


async def test_fixed_tariffs_have_none_of_it(setup, hass_storage) -> None:  # noqa: F811
    await _prices(setup)
    await setup.start(tariff("2025-01-01", 0.2), tariff("2025-11-16", 0.25))
    assert "price_source" not in _attributes(setup, "previous_day")
    devices = (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"]
    assert "price_sensors" not in devices[0]["electricity_costs"]
    assert setup.entry.runtime_data.costs["electricity"].prices is None
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    await settle(setup.hass)
    assert STORE not in hass_storage


async def test_changed_to_a_fixed_price_and_removed(setup, hass_storage) -> None:  # noqa: F811
    hass = setup.hass
    await _prices(setup)
    await setup.start(*TARIFFS)
    subentry = setup.entry.subentries["power_2025-11-16"]
    hass.config_entries.async_update_subentry(setup.entry, subentry, data={"valid_from": "2025-11-16", "price": 0.25})
    await settle(hass)
    assert (await changes(hass, HEATING))[YESTERDAY.isoformat()] == pytest.approx(14 * 0.25)
    assert _attributes(setup, "previous_day")["estimated_days"] == 0
    # The averages stay, for the day the sensor is entered again.
    assert hass_storage[STORE]["data"]["prices"][SENSOR]["days"][YESTERDAY.isoformat()] == [0.3, 1.0]
    assert await hass.config_entries.async_remove(setup.entry.entry_id)
    await settle(hass)
    assert not {STORE, DIARY} & hass_storage.keys()


async def test_day_of_23_hours(extras_hass) -> None:
    await extras_hass.config.async_set_time_zone("Europe/Zurich")
    assert day_start(date(2027, 3, 29)) - day_start(date(2027, 3, 28)) == timedelta(hours=23)
    assert day_start(date(2027, 11, 1)) - day_start(date(2027, 10, 31)) == timedelta(hours=25)


# ---------------------------------------------------------------------- the form


async def test_tariff_with_a_sensor_in_the_form(setup) -> None:  # noqa: F811
    hass, flow = setup.hass, setup.hass.config_entries.subentries
    await _prices(setup)
    hass.states.async_set("sensor.test_power", "400", {"unit_of_measurement": "W"})
    er.async_get(hass).async_get_or_create("sensor", "test", "asleep", suggested_object_id="test_asleep", unit_of_measurement="EUR/kWh")
    await setup.start()
    result = await _open(setup)
    assert [str(key) for key in result["data_schema"].schema] == ["valid_from", "price", "price_entity"]
    for sensor, error in (("sensor.test_none", "price_entity_missing"), ("sensor.test_power", "price_unit")):
        result = await flow.async_configure(
            result["flow_id"], {"valid_from": "2025-11-16", "price": 0.25, "price_entity": sensor}
        )
        assert (result["type"], result["errors"]) == (FlowResultType.FORM, {"price_entity": error})
    result = await flow.async_configure(result["flow_id"], {"valid_from": "2025-11-16", "price": 0.25, "price_entity": SENSOR})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await settle(hass)
    subentry, = setup.entry.subentries.values()
    assert dict(subentry.data) == {"valid_from": "2025-11-16", "price": 0.25, "price_entity": SENSOR}
    assert (subentry.title, subentry.unique_id) == (f"2025-11-16: {SENSOR}", "electricity_tariff_2025-11-16")
    assert setup.state("electricity_cost_previous_day").state == "5.1"

    # A sensor that has no state right now is known by its unit in the registry.
    result = await _open(setup, subentry.subentry_id)
    suggested = {str(key): (key.description or {}).get("suggested_value") for key in result["data_schema"].schema}
    assert suggested["price_entity"] == SENSOR
    result = await flow.async_configure(
        result["flow_id"], {"valid_from": "2025-11-16", "price": 0.25, "price_entity": "sensor.test_asleep"}
    )
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reconfigure_successful")
    await settle(hass)
    assert setup.state("electricity_cost_previous_day").state == "4.25"

    # Emptied: a fixed price again.
    result = await _open(setup, subentry.subentry_id)
    result = await flow.async_configure(result["flow_id"], {"valid_from": "2025-11-16", "price": 0.3})
    await settle(hass)
    subentry, = setup.entry.subentries.values()
    assert dict(subentry.data) == {"valid_from": "2025-11-16", "price": 0.3}
    assert subentry.title == "2025-11-16: 0.3 EUR/kWh"
    assert "price_source" not in _attributes(setup, "previous_day")


async def test_sensor_the_recorder_leaves_out(setup) -> None:  # noqa: F811
    from homeassistant.components.recorder import get_instance

    await _prices(setup)
    await setup.start()
    result = await _open(setup)
    get_instance(setup.hass).entity_filter = lambda entity_id: entity_id != SENSOR
    result = await setup.hass.config_entries.subentries.async_configure(
        result["flow_id"], {"valid_from": "2025-11-16", "price": 0.25, "price_entity": SENSOR}
    )
    assert result["errors"] == {"price_entity": "price_not_recorded"}
    assert SUBENTRY_ELECTRICITY_TARIFF not in {s.subentry_type for s in setup.entry.subentries.values()}
