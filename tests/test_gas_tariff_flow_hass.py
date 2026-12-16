"""Adding and changing gas tariffs in the user interface (needs the test harness)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.const import SUBENTRY_GAS_TARIFF

from .common import feature, num
from .gas_setup import Boiler, House, add_core_entry, add_extras_entry, local, tariff

TODAY = date(2025, 12, 10)
NEW = {"valid_from": "2026-01-01", "calorific_value": 11.5, "z_number": 0.96, "price": 0.1234, "standing_charge": 182.5}


async def _setup(hass, *tariffs: dict[str, Any], unit: str = "cubicMeter", features: list | None = None):
    hass.config.currency = "EUR"
    boiler = Boiler()
    now = dt_util.now()
    house = House(lambda day: (4.0, 1.0))
    boiler.report(house.features(now, unit) if features is None else features, now)
    add_core_entry(hass, boiler)
    entry = add_extras_entry(hass, {}, subentries_data=list(tariffs))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


async def _open(hass, entry, subentry_id: str | None = None):
    context = {"source": "user"} if subentry_id is None else {"source": "reconfigure", "subentry_id": subentry_id}
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_GAS_TARIFF), context=context
    )


def _fields(result) -> dict[str, Any]:
    return {str(m): (m.description or {}).get("suggested_value") for m in result["data_schema"].schema}


async def test_add_a_tariff(extras_hass) -> None:
    hass = extras_hass
    entry = await _setup(hass)
    result = await _open(hass, entry)
    assert (result["type"], result["step_id"], result["errors"]) == (FlowResultType.FORM, "user", {})
    assert result["description_placeholders"] == {"currency": "EUR"}
    assert _fields(result) == dict.fromkeys(NEW)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], NEW)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    subentry, = entry.subentries.values()
    assert dict(subentry.data) == NEW
    assert subentry.title == "2026-01-01: 0.1234 EUR/kWh"
    tracker = entry.runtime_data.gas  # reloaded with it
    assert tracker.tariffs[0].valid_from == date(2026, 1, 1)
    assert tracker.tariffs[0].factor == pytest.approx(11.04)


async def test_date_is_stored_in_iso_format(extras_hass) -> None:
    """The form sends 2026-01-05, but the API takes other spellings too."""
    hass = extras_hass
    entry = await _setup(hass)
    result = await _open(hass, entry)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**NEW, "valid_from": "2026-1-5"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    subentry, = entry.subentries.values()
    assert (subentry.data["valid_from"], subentry.unique_id) == ("2026-01-05", "2026-01-05")
    assert entry.state is ConfigEntryState.LOADED


async def test_next_tariff_starts_with_the_values_of_the_latest(extras_hass) -> None:
    hass = extras_hass
    entry = await _setup(hass, tariff("2025-11-16", price=0.12), tariff("2025-01-01", price=0.1))
    fields = _fields(await _open(hass, entry))
    assert (fields["valid_from"], fields["price"], fields["calorific_value"]) == (None, 0.12, 10.0)


async def test_the_same_date_twice_is_an_error_in_the_form(extras_hass) -> None:
    hass = extras_hass
    entry = await _setup(hass, tariff("2026-01-01"))
    result = await _open(hass, entry)
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], NEW)
    assert (result["type"], result["errors"]) == (FlowResultType.FORM, {"valid_from": "date_exists"})
    assert _fields(result) == NEW  # nothing to type again
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {**NEW, "valid_from": "2026-02-01"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("values", "ok"),
    [
        ({"calorific_value": 1.15}, False),  # comma in the wrong place
        ({"calorific_value": 115.0}, False),
        ({"calorific_value": 5.1, "z_number": 0.96}, False),
        ({"calorific_value": 11.04, "z_number": None}, True),  # the finished factor
    ],
)
async def test_conversion_is_checked(extras_hass, values, ok) -> None:
    hass = extras_hass
    entry = await _setup(hass)
    result = await _open(hass, entry)
    data = {k: v for k, v in {**NEW, **values}.items() if v is not None}
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], data)
    await hass.async_block_till_done(wait_background_tasks=True)
    if ok:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.runtime_data.gas.tariffs[0].factor == 11.04
    else:
        assert result["errors"] == {"calorific_value": "factor_out_of_range"}


async def test_change_a_tariff(extras_hass) -> None:
    hass = extras_hass
    entry = await _setup(hass, tariff("2025-01-01"), tariff("2025-11-16"))
    result = await _open(hass, entry, "tariff_2025-11-16")
    assert result["step_id"] == "reconfigure"
    assert _fields(result)["valid_from"] == "2025-11-16"
    # The date of the other one is taken, its own is not.
    taken = {**NEW, "valid_from": "2025-01-01"}
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], taken)
    assert result["errors"] == {"valid_from": "date_exists"}
    data = {"valid_from": "2025-11-17", "calorific_value": 10.5, "price": 0.2}
    result = await hass.config_entries.subentries.async_configure(result["flow_id"], data)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reconfigure_successful")
    await hass.async_block_till_done(wait_background_tasks=True)
    subentry = entry.subentries["tariff_2025-11-16"]
    assert dict(subentry.data) == data  # the emptied standing charge is gone
    assert (subentry.unique_id, subentry.title) == ("2025-11-17", "2025-11-17: 0.2 EUR/kWh")
    assert [t.valid_from.isoformat() for t in entry.runtime_data.gas.tariffs] == ["2025-01-01", "2025-11-17"]


async def test_device_in_kwh_is_not_asked_for_a_conversion(extras_hass) -> None:
    hass = extras_hass
    entry = await _setup(hass, unit="kilowattHour")
    result = await _open(hass, entry)
    assert set(_fields(result)) == {"valid_from", "price", "standing_charge"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"valid_from": "2025-01-01", "price": 0.1}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.gas.tariffs[0].factor is None


async def test_no_form_without_gas(extras_hass) -> None:
    hass = extras_hass
    heat_pump = [feature("heating.boiler.temperature", {"value": num(50, "celsius")})]
    entry = await _setup(hass, features=heat_pump)
    result = await _open(hass, entry)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_gas_device")


async def test_no_form_without_current_data(extras_hass, freezer) -> None:
    hass = extras_hass
    freezer.move_to(local(TODAY))
    entry = await _setup(hass)
    freezer.move_to(local(TODAY + timedelta(days=1)))
    await entry.runtime_data.async_refresh()
    result = await _open(hass, entry)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "no_current_data")
    await hass.config_entries.async_unload(entry.entry_id)
    result = await _open(hass, entry)
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "entry_not_loaded")
