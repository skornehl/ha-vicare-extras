"""Adding and changing gas tariffs in the user interface (needs the test harness)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.tariffs import day_ranges as _day_ranges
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
    assert result["description_placeholders"]["currency"] == "EUR"
    assert _fields(result) == dict.fromkeys([*NEW, "bill"])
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
    assert (subentry.data["valid_from"], subentry.unique_id) == ("2026-01-05", "gas_tariff_2026-01-05")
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
    assert _fields(result) == {**NEW, "bill": None}  # nothing to type again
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
    assert (subentry.unique_id, subentry.title) == ("gas_tariff_2025-11-17", "2025-11-17: 0.2 EUR/kWh")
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


# ------------------------------------------------------------- factor from the bill

BILL = {"kwh": 12000.0, "from": "2025-01-08", "to": "2025-11-14"}
WITH_BILL = {"valid_from": "2025-01-01", "price": 0.1, "bill": BILL}


@pytest.fixture
async def december(extras_hass, freezer):
    """10 December 2025; the lists know every day since December 2024: 5 m³ each."""
    await extras_hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(local(TODAY))
    return extras_hass


async def _send(hass, result, data):
    return await hass.config_entries.subentries.async_configure(result["flow_id"], data)


def _bill_fields(result) -> dict[str, Any]:
    part, = (value for marker, value in result["data_schema"].schema.items() if marker == "bill")
    return {str(m): (m.description or {}).get("suggested_value") for m in part.schema.schema} | {
        "collapsed": part.options["collapsed"]
    }


async def test_factor_is_shown_before_it_is_saved(december, hass_storage) -> None:
    hass = december
    entry = await _setup(hass)
    result = await _open(hass, entry)
    assert _bill_fields(result) == {"kwh": None, "from": None, "to": None, "collapsed": True}
    result = await _send(hass, result, WITH_BILL)
    assert (result["type"], result["step_id"]) == (FlowResultType.FORM, "bill")
    # 8 January to 14 November: 311 days with 5 m³, from the months of the list
    assert result["description_placeholders"] == {
        "kwh": "12000", "gas": "1555.0", "factor": "7.717", "days": "311", "estimated": "311"
    }
    assert entry.subentries == {}
    assert not [key for key in hass_storage if "gas_diary" in key]  # nothing kept from looking
    result = await _send(hass, result, {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    subentry, = entry.subentries.values()
    assert subentry.data["bill"] == {**BILL, "factor": pytest.approx(12000 / 1555)}
    assert "calorific_value" not in subentry.data
    tariff, = entry.runtime_data.gas.current_tariffs
    assert tariff.factor == pytest.approx(12000 / 1555)


async def test_next_tariff_can_use_the_same_bill(december) -> None:
    """It is filled in already."""
    hass = december
    entry = await _setup(hass)
    result = await _send(hass, await _open(hass, entry), WITH_BILL)
    await _send(hass, result, {})
    await hass.async_block_till_done(wait_background_tasks=True)
    result = await _open(hass, entry)
    assert _bill_fields(result) == {**BILL, "collapsed": False}
    result = await _send(hass, result, {"valid_from": "2025-07-01", "price": 0.2, "bill": BILL})
    assert result["step_id"] == "bill"
    await _send(hass, result, {})
    await hass.async_block_till_done(wait_background_tasks=True)
    first, second = entry.runtime_data.gas.current_tariffs
    assert first.bill == second.bill
    assert first.factor == second.factor


@pytest.mark.parametrize(
    ("data", "errors", "placeholders"),
    [
        ({"bill": {}}, {"calorific_value": "conversion_missing"}, {}),
        ({"calorific_value": 11.0}, {"calorific_value": "choose_one"}, {}),
        ({"bill": {"from": BILL["from"], "to": BILL["to"]}}, {"calorific_value": "conversion_missing"}, {}),
        ({"bill": {"kwh": 12000.0}}, {"base": "bill_incomplete"}, {}),
        ({"bill": {**BILL, "to": "2025-01-07"}}, {"base": "bill_period"}, {}),
        ({"bill": {**BILL, "to": "2025-12-10"}}, {"base": "bill_not_over"}, {}),
        (
            {"bill": {**BILL, "from": "2024-11-08"}},
            {"base": "bill_days_missing"},
            {"missing": "2024-11-08 – 2024-11-30"},
        ),
        ({"bill": {**BILL, "kwh": 1200.0}}, {"base": "bill_factor_out_of_range"}, {"factor": "0.77", "gas": "1555.0"}),
    ],
)
async def test_what_can_be_wrong_with_a_bill(december, data, errors, placeholders) -> None:
    hass = december
    entry = await _setup(hass)
    result = await _send(hass, await _open(hass, entry), {**WITH_BILL, **data})
    assert (result["type"], result["errors"]) == (FlowResultType.FORM, errors)
    assert placeholders.items() <= result["description_placeholders"].items()
    # And it can be put right.
    result = await _send(hass, result, WITH_BILL)
    assert result["step_id"] == "bill"


async def test_state_number_goes_with_the_calorific_value(december) -> None:
    """Left over in the form when only the calorific value was emptied."""
    hass = december
    entry = await _setup(hass)
    result = await _send(hass, await _open(hass, entry), {**WITH_BILL, "z_number": 0.96})
    await _send(hass, result, {})
    await hass.async_block_till_done(wait_background_tasks=True)
    subentry, = entry.subentries.values()
    assert "z_number" not in subentry.data


async def test_price_can_be_corrected_when_the_days_of_the_bill_are_gone(december) -> None:
    hass = december
    old = {"kwh": 15000.0, "from": "2022-01-01", "to": "2022-12-31", "factor": 10.5}
    data = {"valid_from": "2022-01-01", "price": 0.1, "bill": old}
    entry = await _setup(hass, {**tariff("2022-01-01"), "data": data})
    assert entry.runtime_data.gas.current_tariffs[0].factor == 10.5
    result = await _open(hass, entry, "tariff_2022-01-01")
    shown = {key: old[key] for key in ("kwh", "from", "to")}
    result = await _send(hass, result, {"valid_from": "2022-01-01", "price": 0.2, "bill": shown})
    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "reconfigure_successful")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert dict(entry.subentries["tariff_2022-01-01"].data) == {**data, "price": 0.2}


async def test_new_tariff_with_the_bill_of_another_one(december) -> None:
    """Its days are gone, but the other tariff still has the factor."""
    hass = december
    old = {"kwh": 15000.0, "from": "2022-01-01", "to": "2022-12-31", "factor": 10.5}
    entry = await _setup(hass, {**tariff("2022-01-01"), "data": {"valid_from": "2022-01-01", "price": 0.1, "bill": old}})
    result = await _open(hass, entry)
    shown = {key: old[key] for key in ("kwh", "from", "to")}
    result = await _send(hass, result, {"valid_from": "2022-07-01", "price": 0.2, "bill": shown})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [t.factor for t in entry.runtime_data.gas.current_tariffs] == [10.5, 10.5]
    # Another bill of that year is refused.
    result = await _open(hass, entry)
    result = await _send(hass, result, {"valid_from": "2022-08-01", "price": 0.2, "bill": {**shown, "kwh": 15001.0}})
    assert result["errors"] == {"base": "bill_days_missing"}


async def test_bill_that_no_longer_fits_is_not_taken_from_another_tariff(december) -> None:
    """Its days are known and say something else, so the old factor is no help."""
    hass = december
    old = {**BILL, "kwh": 1200.0, "factor": 10.5}
    entry = await _setup(hass, {**tariff("2025-01-08"), "data": {"valid_from": "2025-01-08", "price": 0.1, "bill": old}})
    bill = {key: old[key] for key in ("kwh", "from", "to")}
    result = await _send(hass, await _open(hass, entry), {"valid_from": "2025-07-01", "price": 0.2, "bill": bill})
    assert (result["type"], result["errors"]) == (FlowResultType.FORM, {"base": "bill_factor_out_of_range"})


async def test_change_from_the_bill_to_the_calorific_value(december) -> None:
    hass = december
    entry = await _setup(hass)
    await _send(hass, await _send(hass, await _open(hass, entry), WITH_BILL), {})
    await hass.async_block_till_done(wait_background_tasks=True)
    subentry, = entry.subentries.values()
    result = await _open(hass, entry, subentry.subentry_id)
    # The form of Home Assistant can empty the kWh, but not a date.
    dates = {"from": BILL["from"], "to": BILL["to"]}
    data = {"valid_from": "2025-01-01", "price": 0.1, "calorific_value": 11.0, "bill": dates}
    result = await _send(hass, result, data)
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "bill" not in entry.subentries[subentry.subentry_id].data
    assert entry.runtime_data.gas.current_tariffs[0].factor == 11.0


def test_missing_days_are_named_as_ranges() -> None:
    first = date(2025, 1, 30)
    days = [first + timedelta(days=i) for i in (0, 1, 2, 5, 9, 10, 20)]
    assert _day_ranges(days) == "2025-01-30 – 2025-02-01, 2025-02-04, 2025-02-08 – 2025-02-09, …"
    assert _day_ranges(days[:1]) == "2025-01-30"
