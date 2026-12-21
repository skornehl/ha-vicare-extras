"""The electricity tab of the settings page: tariffs with a date and a price.

Three houses: a heat pump without gas, a gas boiler that reports its auxiliary
power, and a gas boiler that reports none. Only invented values.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.setup import async_setup_component

from custom_components.vicare_extras import texts
from custom_components.vicare_extras.const import DOMAIN
from custom_components.vicare_extras.settings_page import _revision
from custom_components.vicare_extras.texts import read_page_texts

from .gas_setup import local, settle, tariff as gas_tariff
from .gas_setup import House
from .test_electricity_costs_hass import PREFIX, HeatPump, tariff
from .test_gas_tracker_hass import HOUSE, TODAY, Setup, _quiet_database  # noqa: F401 - fixture
from .test_settings_page_hass import Page
from .test_upgrade_1_8_0_hass import _WithPower


class _BoilerAndHeatPump(Setup):
    """One entry: a gas boiler without auxiliary power, and a heat pump."""

    def __init__(self, hass, freezer) -> None:
        super().__init__(hass, freezer, HOUSE, boilers=2)
        self.pump = House(lambda day: (10.0, 3.0), circuits=("heating", "dhw", "total"), prefix=PREFIX)

    def report(self, now: datetime, device: int = 0) -> None:
        self.move_to(now)
        self.boiler.report(self.house.features(now, self.unit), now, 0)
        self.boiler.report(self.pump.features(now, "kilowattHour"), now, 1)


@pytest.fixture
async def clock(recorder_mock, extras_hass, hass_storage, freezer):
    """Before the websocket: its token would be from the future otherwise."""
    await extras_hass.config.async_set_time_zone("Europe/Berlin")
    extras_hass.config.currency = "EUR"
    freezer.move_to(local(TODAY))


@pytest.fixture
async def open_page(clock, extras_hass, freezer, hass_ws_client):
    async def opened(house: str, *tariffs: dict[str, Any]) -> Page:
        setup = {
            "heat_pump": lambda: HeatPump(extras_hass, freezer),
            "boiler_with_power": lambda: Setup(extras_hass, freezer, _WithPower(HOUSE)),
            "boiler": lambda: Setup(extras_hass, freezer),
            "boiler_and_heat_pump": lambda: _BoilerAndHeatPump(extras_hass, freezer),
        }[house]()
        assert await async_setup_component(extras_hass, "http", {})
        extras_hass.http.app._router.freeze = lambda: None  # noqa: SLF001
        await setup.start(*tariffs)
        return Page(setup, await hass_ws_client(extras_hass))

    return opened


async def _send(view: Page, command: str, **data: Any) -> Any:
    """Like Page.send, for messages with a `kind` of their own."""
    await view.client.send_json_auto_id({"type": f"{DOMAIN}/settings/{command}", **data})
    result = await view.client.receive_json()
    await settle(view.setup.hass)
    return result["result"] if result["success"] else result["error"]


def _stored(view: Page) -> dict[str, tuple[str, str | None, dict[str, Any]]]:
    """The tariffs as stored: by id, type, unique ID and data."""
    return {
        key: (item.subentry_type, item.unique_id, dict(item.data))
        for key, item in view.setup.entry.subentries.items()
    }


async def test_a_heat_pump(open_page, caplog) -> None:
    caplog.set_level(logging.INFO)
    view = await open_page("heat_pump", tariff("2025-01-01", 0.3))
    answer = await view.get()
    assert answer["gas"] is None
    electricity = answer["electricity"]
    assert (electricity["units"], electricity["readable"]) == (["kWh"], True)
    assert len(electricity["without_gas"]) == 1
    first, = electricity["tariffs"]
    assert (first["id"], first["data"], first["until"]) == ("power_2025-01-01", {"valid_from": "2025-01-01", "price": 0.3}, None)
    assert first["cost"] > 0 and first["days"] > 0
    device, = electricity["devices"]
    # Nothing for the tab of the old months: electricity has none.
    assert set(device) == {"id", "name", "unit", "total", "summary"}
    assert device["unit"] == "kWh" and device["summary"]["previous_day"]["cost"] > 0

    # A new one: a date and a price, nothing else
    result = await _send(view, 
        "save_tariff", kind="electricity", revision=electricity["revision"], changes={"valid_from": "2025-11-16", "price": 0.32}
    )
    assert result["saved"]
    electricity = (await view.get())["electricity"]
    assert [(t["data"], t["until"]) for t in electricity["tariffs"]] == [
        ({"valid_from": "2025-01-01", "price": 0.3}, "2025-11-15"),
        ({"valid_from": "2025-11-16", "price": 0.32}, None),
    ]
    new = electricity["tariffs"][1]["id"]
    assert _stored(view)[new][:2] == ("electricity_tariff", "electricity_tariff_2025-11-16")
    assert "settings page, electricity tariff new: price, valid_from" in caplog.text

    # Changed, and refused as in the dialog
    first = electricity["tariffs"][0]
    assert (await _send(view, "save_tariff", tariff=first["id"], revision=first["revision"], changes={"price": 0.25}))["saved"]
    first = (await view.get())["electricity"]["tariffs"][0]
    assert first["data"] == {"valid_from": "2025-01-01", "price": 0.25}
    for changes, wrong in (
        ({"standing_charge": 100.0}, ("standing_charge", "unknown")),
        ({"price": "cheap"}, ("price", "invalid")),
        ({"valid_from": "2025-11-16"}, ("valid_from", "date_exists")),
    ):
        result = await _send(view, "save_tariff", tariff=first["id"], revision=first["revision"], changes=changes)
        assert (result["saved"], result["errors"][0]["setting"], result["errors"][0]["error"]) == (False, *wrong)
    revision = (await view.get())["electricity"]["revision"]
    result = await _send(view, "save_tariff", kind="electricity", revision=revision, changes={"price": 0.4})
    assert result["errors"][0]["setting"] == "valid_from"
    assert (await _send(view, "save_tariff", tariff=first["id"], revision="old", changes={"price": 0.2}))["code"] == "changed"

    # Deleted
    assert (await _send(view, "delete_tariff", tariff=new, revision=electricity["tariffs"][1]["revision"]))["saved"]
    assert [t["id"] for t in (await view.get())["electricity"]["tariffs"]] == [first["id"]]
    assert f"Deleted on the settings page: electricity tariff {new}" in caplog.text


async def test_a_new_tariff_starts_with_the_price_of_the_latest(open_page) -> None:
    view = await open_page("heat_pump", tariff("2025-01-01", 0.3))
    revision = (await view.get())["electricity"]["revision"]
    assert (await _send(view, "save_tariff", kind="electricity", revision=revision, changes={"valid_from": "2025-06-01"}))["saved"]
    assert [t["data"]["price"] for t in (await view.get())["electricity"]["tariffs"]] == [0.3, 0.3]


async def test_a_gas_boiler_with_auxiliary_power(open_page) -> None:
    """It gets the tab, and needs no tariff: nothing waits for one."""
    view = await open_page("boiler_with_power", gas_tariff("2025-01-01"))
    answer = await view.get()
    assert answer["ready"]
    assert (answer["electricity"]["units"], answer["electricity"]["tariffs"]) == (["kWh"], [])
    # It has gas: nothing asks for an electricity tariff.
    assert answer["electricity"]["without_gas"] == []
    gas = answer["gas"]

    # From the same day as the gas tariff: each kind has its own.
    result = await _send(view, 
        "save_tariff", kind="electricity", revision=answer["electricity"]["revision"], changes={"valid_from": "2025-01-01", "price": 0.3}
    )
    assert result["saved"]
    answer = await view.get()
    assert {stored[:2] for stored in _stored(view).values()} == {
        ("gas_tariff", "gas_tariff_2025-01-01"),
        ("electricity_tariff", "electricity_tariff_2025-01-01"),
    }
    # Gas is as it was: a draft of a gas tariff is no conflict now.
    assert (answer["gas"]["revision"], answer["gas"]["tariffs"][0]["revision"]) == (gas["revision"], gas["tariffs"][0]["revision"])
    power = answer["electricity"]["tariffs"][0]

    # The kind of a stored tariff is its own, not the one sent.
    gas_one = gas["tariffs"][0]
    refused = await _send(view, 
        "save_tariff", tariff=gas_one["id"], kind="electricity", revision=gas_one["revision"], changes={"price": 0.2}
    )
    assert refused["code"] == "not_found"
    result = await _send(view, "save_tariff", tariff=power["id"], revision=power["revision"], changes={"standing_charge": 50.0})
    assert result["errors"][0] == {"setting": "standing_charge", "error": "unknown", "placeholders": {}}
    assert (await _send(view, "save_tariff", tariff=gas_one["id"], revision=gas_one["revision"], changes={"price": 0.2}))["saved"]
    assert _stored(view)[gas_one["id"]][2] == {**gas_one["data"], "price": 0.2}
    assert (await _send(view, "delete_tariff", tariff="nothing", revision="x"))["code"] == "not_found"


async def test_a_gas_boiler_without_auxiliary_power(open_page) -> None:
    view = await open_page("boiler", gas_tariff("2025-01-01"))
    assert (await view.get())["electricity"] is None
    result = await _send(view, "save_tariff", kind="electricity", revision=_revision([]), changes={"valid_from": "2025-01-01", "price": 0.3})
    assert result["errors"][0] == {"setting": "base", "error": "no_electricity_device", "placeholders": {}}
    assert len(_stored(view)) == 1


async def test_texts_of_the_tab() -> None:
    german = read_page_texts("de")
    assert german["text"]["tab_electricity"] == "Strom"
    assert german["label"]["electricity_tariff"]["price"]
    assert "{currency}" in german["help"]["electricity_tariff"]["price"]
    assert german["error"]["no_electricity_device"]
    # Gas keeps its own labels.
    assert german["label"]["tariff"]["price"] and "standing_charge" not in german["label"]["electricity_tariff"]


async def test_texts_without_electricity_keep_gas(tmp_path: Path, caplog) -> None:
    """A translation without the electricity dialog: the page still has everything of gas."""
    english = json.loads((Path(texts.__file__).parent / "translations" / "en.json").read_text("utf-8"))
    del english["config_subentries"]["electricity_tariff"]
    file = tmp_path / "en.json"
    file.write_text(json.dumps(english), "utf-8")
    with patch.object(texts, "_files", return_value=[file]):
        shown = read_page_texts("en")
    assert shown["label"]["tariff"]["price"] and shown["text"]["tab_gas"]
    assert shown["label"]["electricity_tariff"] == {}
    assert "Cannot use en.json for the settings page" in caplog.text


async def test_a_heat_pump_next_to_a_gas_boiler(open_page) -> None:
    """Without an electricity tariff the heat pump has no costs at all: the page asks for one."""
    view = await open_page("boiler_and_heat_pump", gas_tariff("2025-01-01"))
    answer = await view.get()
    assert answer["gas"]["tariffs"] and answer["electricity"]["tariffs"] == []
    assert len(answer["electricity"]["without_gas"]) == 1


async def test_price_sensor_and_meter(open_page, recorder_mock) -> None:
    """A tariff takes a price sensor on the page; the meter of the heat pump is shown."""
    hass_meter = {
        "data": {"device": "7633_dev_1", "meter": "sensor.test_meter", "since": "2025-12-11", "rod_meter": "sensor.test_rod"},
        "subentry_type": "electricity_meter", "title": "Heat pump", "unique_id": "electricity_meter_7633_dev_1",
        "subentry_id": "the_meter",
    }
    view = await open_page("heat_pump", tariff("2025-01-01", 0.3), hass_meter)
    hass = view.setup.hass
    hass.states.async_set("sensor.test_price", "0.31", {"unit_of_measurement": "EUR/kWh", "friendly_name": "Spot price"})
    hass.states.async_set("sensor.test_cents", "31", {"unit_of_measurement": "ct/kWh"})
    hass.states.async_set("sensor.test_meter", "50", {"unit_of_measurement": "kWh", "friendly_name": "Heat pump energy"})
    await settle(hass)
    electricity = (await view.get())["electricity"]
    assert electricity["price_sensors"] == [{"id": "sensor.test_price", "name": "Spot price"}]
    assert electricity["meters"] == [
        {"device": electricity["devices"][0]["name"], "meter": "Heat pump energy", "rod_meter": "sensor.test_rod", "rod_in_meter": False, "since": "2025-12-11"}
    ]
    first = electricity["tariffs"][0]
    for sensor, wrong in (("sensor.test_nothing", "price_entity_missing"), ("sensor.test_cents", "price_unit"), (5, "invalid")):
        result = await _send(view, "save_tariff", tariff=first["id"], revision=first["revision"], changes={"price_entity": sensor})
        assert (result["saved"], result["errors"][0]["setting"], result["errors"][0]["error"]) == (False, "price_entity", wrong)
    assert read_page_texts("en")["error"]["price_unit"].startswith("The sensor has to show a price")
    german = read_page_texts("de")["error"]
    assert german["date_exists"] == "Es gibt schon einen Tarif ab diesem Datum."
    assert german["price_unit"] != read_page_texts("en")["error"]["price_unit"]

    result = await _send(view, "save_tariff", tariff=first["id"], revision=first["revision"], changes={"price_entity": "sensor.test_price"})
    assert result["saved"]
    first = (await view.get())["electricity"]["tariffs"][0]
    assert first["data"] == {"valid_from": "2025-01-01", "price": 0.3, "price_entity": "sensor.test_price"}
    # A new one starts with the sensor of the latest; the page can take it away.
    revision = (await view.get())["electricity"]["revision"]
    assert (await _send(view, "save_tariff", kind="electricity", revision=revision, changes={"valid_from": "2025-11-16"}))["saved"]
    new = (await view.get())["electricity"]["tariffs"][1]
    assert new["data"] == {"valid_from": "2025-11-16", "price": 0.3, "price_entity": "sensor.test_price"}
    assert (await _send(view, "save_tariff", tariff=new["id"], revision=new["revision"], changes={"price_entity": None}))["saved"]
    assert (await view.get())["electricity"]["tariffs"][1]["data"] == {"valid_from": "2025-11-16", "price": 0.3}
    # The sensor of a tariff stays in the list when it is gone.
    hass.states.async_remove("sensor.test_price")
    await settle(hass)
    assert (await view.get())["electricity"]["price_sensors"] == [{"id": "sensor.test_price", "name": "sensor.test_price"}]
