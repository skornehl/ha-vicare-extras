"""The commands of the settings page against a real recorder (needs the test harness).

The numbers are invented, see test_gas_tracker_hass.py: the house burns 3 m³ a
day for heating until 15 November 2025 and 5 m³ after, and 1 m³ for hot water.
"""

from __future__ import annotations

from datetime import date
import logging
from typing import Any
from unittest.mock import patch

import pytest

from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from custom_components.vicare_extras.const import DOMAIN, VICARE_DOMAIN
from custom_components.vicare_extras.costs import DayCost, summarize
from custom_components.vicare_extras.settings_page import _missing_of

from .gas_setup import IDENT, local, settle, tariff
from .test_gas_bill_hass import billed
from .test_gas_tracker_hass import TODAY, Setup, _quiet_database, setup  # noqa: F401 - fixtures

OLD_BILL = {"kwh": 3000.0, "from": "2024-12-01", "to": "2025-02-28"}
NEW_BILL = {"kwh": 6000.0, "from": "2025-06-01", "to": "2025-11-30"}


class Page:
    """The page: one websocket of an administrator."""

    def __init__(self, setup: Setup, client: Any) -> None:
        self.setup = setup
        self.client = client

    async def send(self, kind: str, **data: Any) -> Any:
        await self.client.send_json_auto_id({"type": f"{DOMAIN}/settings/{kind}", **data})
        result = await self.client.receive_json()
        await settle(self.setup.hass)
        if not result["success"]:
            return result["error"]
        return result["result"]

    async def get(self) -> dict[str, Any]:
        answer = await self.send("get")
        assert answer["ready"], "the costs are not worked out yet"
        return answer


@pytest.fixture
async def page(setup, hass_ws_client):  # noqa: F811
    async def open_page(*tariffs: dict[str, Any], **kw: Any) -> Page:
        # The web server first, kept open for new routes as Home Assistant's own
        # server keeps it; not every test client does that.
        assert await async_setup_component(setup.hass, "http", {})
        setup.hass.http.app._router.freeze = lambda: None  # noqa: SLF001
        await setup.start(*tariffs, **kw)
        return Page(setup, await hass_ws_client(setup.hass))

    return open_page


def _device_id(setup: Setup) -> str:
    registry = dr.async_get(setup.hass)
    device, = (d for d in dr.async_entries_for_config_entry(registry, setup.entry.entry_id) if (VICARE_DOMAIN, IDENT) in d.identifiers)
    return device.id


async def test_what_the_page_reads(page) -> None:
    view = await page(tariff("2025-01-01", 0.1), billed("2025-11-16", 0.16, 2000.0, date(2023, 3, 1), date(2023, 3, 31)))
    answer = await view.get()
    assert answer["options"] == {
        "calorific_value": None, "allow_raw_commands": False,
        "import_electricity_statistics": False, "import_gas_statistics": False,
    }
    gas = answer["gas"]
    assert (gas["units"], gas["readable"]) == (["m³"], True)
    first, second = gas["tariffs"]
    assert (first["until"], second["until"]) == ("2025-11-15", None)
    assert (first["factor"], first["bill"], second["bill"]) == (10.0, None, "2023-03-01/2023-03-31/2000.0")
    # The bill is shown once; nothing is known of that March, so it gives no factor any more.
    bill, = gas["bills"]
    assert (bill["tariffs"], bill["gives_factor"], bill["factor"]) == ([second["id"]], False, 9.9)
    assert bill["missing"] == [["2023-03-01", "2023-03-31"]]
    # Without it the tariff would have no way from m³ to kWh: it cannot go.
    assert bill["if_deleted"] == {"others": [], "refused": ["2025-11-16"]}
    # Costs since the start of each tariff, as the sensors have them.
    assert first["cost"] is not None and second["cost"] is not None
    device, = gas["devices"]
    assert device["id"] == _device_id(view.setup)
    assert device["summary"]["previous_day"]["period"] == "2025-12-09"
    assert (device["summary"]["previous_day"]["missing_days"], device["summary"]["previous_day"]["missing"]) == (0, [])
    # The page names the missing days; they are as many as the overview counts.
    for item in filter(None, device["summary"].values()):
        named = sum((date.fromisoformat(b) - date.fromisoformat(a)).days + 1 for a, b in item["missing"])
        assert named == item["missing_days"], item
    year = device["years"][0]
    assert year["year"] == "2025"
    december = year["months"][0]
    assert (december["month"], december["heating"]["source"]) == ("2025-12", "running")
    november = year["months"][1]
    assert (november["heating"]["value"], november["heating"]["source"]) == (120.0, "viessmann")


@pytest.mark.parametrize("today_known", [False, True])
def test_the_missing_days_are_those_the_overview_counts(today_known: bool) -> None:
    """Days without a cost and days with a circuit missing; today only when it has begun."""
    cost = DayCost(1.0, 10.0, 6.0, 4.0, 1.0, 0.2)
    today = date(2025, 3, 10)
    days = {date(2025, 3, d): cost for d in (1, 4, 5, 6, 8, 9)} | {date(2025, 3, 5): DayCost(1.0, 10.0, 6.0, 4.0, 1.0, 0.2, incomplete=True)}
    days |= {date(2024, 12, 31): cost} | ({today: DayCost(1.0, 10.0, 6.0, 4.0, 1.0, 0.2, incomplete=True)} if today_known else {})
    periods = summarize(days, today)
    for label, expected in {
        "2025-03": [["2025-03-02", "2025-03-03"], ["2025-03-05", "2025-03-05"], ["2025-03-07", "2025-03-07"]] + ([["2025-03-10", "2025-03-10"]] if today_known else []),
        "2025": [["2025-01-01", "2025-02-28"], ["2025-03-02", "2025-03-03"], ["2025-03-05", "2025-03-05"], ["2025-03-07", "2025-03-07"]] + ([["2025-03-10", "2025-03-10"]] if today_known else []),
        "2025-03-05": [["2025-03-05", "2025-03-05"]],
        "2025-03-04": [],
    }.items():
        period = periods.month.get(label) or periods.year.get(label) or periods.day[label]
        missing = _missing_of(periods, label, today)
        assert missing == expected, label
        assert sum((date.fromisoformat(b) - date.fromisoformat(a)).days + 1 for a, b in missing) == period.missing_days


async def test_only_for_administrators(page, hass_ws_client, hass_read_only_access_token) -> None:
    view = await page()
    reader = await hass_ws_client(view.setup.hass, hass_read_only_access_token)
    await reader.send_json_auto_id({"type": f"{DOMAIN}/settings/get"})
    assert (await reader.receive_json())["error"]["code"] == "unauthorized"


async def test_options(page, caplog) -> None:
    view = await page()
    answer = await view.get()
    changes = {"calorific_value": 11.2, "import_gas_statistics": True}
    with caplog.at_level(logging.INFO):
        saved = await view.send("save_options", revision=answer["revision"], changes=changes)
    assert (saved["saved"], saved["ready"], saved["changed"]) == (True, False, ["calorific_value", "import_gas_statistics"])
    assert dict(view.setup.entry.options) == changes
    # The log names what changed, not to what.
    assert "11.2" not in caplog.text
    again = await view.send("save_options", revision=answer["revision"], changes={"allow_raw_commands": True})
    assert again["code"] == "changed"
    wrong = await view.send("save_options", revision=saved["revision"], changes={"calorific_value": 30})
    assert wrong == {"saved": False, "errors": [{"setting": "calorific_value", "error": "invalid", "placeholders": {}}]}
    for month in (1, 13, "7", True, 7.0):
        wrong = await view.send("save_options", revision=saved["revision"], changes={"season_start": month})
        assert wrong["errors"] == [{"setting": "season_start", "error": "invalid", "placeholders": {}}], month
    saved = await view.send("save_options", revision=saved["revision"], changes={"season_start": 7})
    assert (saved["options"]["season_start"], view.setup.entry.options["season_start"]) == (7, 7)
    await settle(view.setup.hass)
    saved = await view.send("save_options", revision=saved["revision"], changes={"season_start": None})
    assert "season_start" not in saved["options"] and "season_start" not in view.setup.entry.options
    await settle(view.setup.hass)
    emptied = await view.send("save_options", revision=saved["revision"], changes={"calorific_value": None})
    assert "calorific_value" not in view.setup.entry.options and emptied["saved"]


async def test_tariffs(page) -> None:
    view = await page(tariff("2025-01-01", 0.1))
    gas = (await view.get())["gas"]
    added = await view.send(
        "save_tariff", revision=gas["revision"], changes={"valid_from": "2025-11-16", "price": 0.2}
    )
    assert added["saved"]
    gas = (await view.get())["gas"]
    old, new = gas["tariffs"]
    # A new one has the values of the latest; the dialog stores the same.
    assert new["data"] == {"valid_from": "2025-11-16", "price": 0.2, "calorific_value": 10.0, "standing_charge": 365.0}
    subentry = view.setup.entry.subentries[new["id"]]
    assert (subentry.title, subentry.unique_id) == ("2025-11-16: 0.2 EUR/kWh", "gas_tariff_2025-11-16")
    taken = await view.send("save_tariff", tariff=new["id"], revision=new["revision"], changes={"valid_from": "2025-01-01"})
    assert taken["errors"][0]["error"] == "date_exists"
    for changes, error in (
        ({"calorific_value": 20.0}, "factor_out_of_range"),
        ({"price": -1}, "invalid"),
        ({"conversion": "bill"}, "no_bill"),
        ({"colour": "red"}, "unknown"),
    ):
        wrong = await view.send("save_tariff", tariff=new["id"], revision=new["revision"], changes=changes)
        assert wrong["errors"][0]["error"] == error, changes
    # Somebody else changed it in the meantime.
    changed = await view.send("save_tariff", tariff=old["id"], revision=new["revision"], changes={"price": 0.3})
    assert changed["code"] == "changed"
    deleted = await view.send("delete_tariff", tariff=new["id"], revision=new["revision"])
    assert deleted["saved"] and len((await view.get())["gas"]["tariffs"]) == 1


async def test_a_bill_goes_into_its_tariffs(page) -> None:
    """Three tariffs; the bill covers the last two, and they are stored and loaded once."""
    view = await page(tariff("2025-01-01", 0.1), tariff("2025-05-01", 0.14), tariff("2025-10-01", 0.16))
    gas = (await view.get())["gas"]
    checked = await view.send("check_bill", bill=NEW_BILL)
    assert checked["error"] is None
    # 183 days, 3 + 1 m³ until 15 November, 5 + 1 after; Viessmann's months are spread over their days.
    assert (checked["days"], checked["quantity"], checked["estimated_days"]) == (183, 168 * 4 + 15 * 6, 183)
    assert checked["factor"] == pytest.approx(6000 / (168 * 4 + 15 * 6))
    assert (checked["tariffs"], checked["split"]) == (["2025-05-01", "2025-10-01"], None)
    with patch.object(view.setup.hass.config_entries, "async_reload", wraps=view.setup.hass.config_entries.async_reload) as reload:
        saved = await view.send("save_bill", revision=gas["revision"], bill=NEW_BILL)
    assert saved["saved"] and reload.call_count == 1
    gas = (await view.get())["gas"]
    assert [t["bill"] for t in gas["tariffs"]] == [None, "2025-06-01/2025-11-30/6000.0", "2025-06-01/2025-11-30/6000.0"]
    # No calorific value next to a bill, as the dialog keeps it.
    assert "calorific_value" not in gas["tariffs"][1]["data"]
    bill, = gas["bills"]
    assert bill["gives_factor"] and bill["factor"] == pytest.approx(checked["factor"])

    # An older bill goes to the first tariff only; deleting the new one gives the others the old one.
    saved = await view.send("save_bill", revision=gas["revision"], bill=OLD_BILL)
    assert saved["tariffs"] == ["2025-01-01"]
    gas = (await view.get())["gas"]
    deleted = await view.send("delete_bill", revision=gas["revision"], bill="2025-06-01/2025-11-30/6000.0")
    assert [item["tariff"] for item in deleted["others"]] == ["2025-05-01", "2025-10-01"]
    gas = (await view.get())["gas"]
    assert {t["bill"] for t in gas["tariffs"]} == {"2024-12-01/2025-02-28/3000.0"}
    # The last one cannot go: the tariffs would not know how to get from m³ to kWh.
    refused = await view.send("delete_bill", revision=gas["revision"], bill="2024-12-01/2025-02-28/3000.0")
    assert refused["errors"][0] == {
        "setting": "base", "error": "bill_needed", "placeholders": {"tariffs": "2025-01-01, 2025-05-01, 2025-10-01"}
    }


async def test_a_new_bill_in_a_tariff_that_runs_on(page) -> None:
    """The years before keep their bill: a new tariff with the same prices takes the new one."""
    view = await page(billed("2024-12-01", 0.1, 3000.0, date(2024, 12, 1), date(2025, 2, 28), 10.0))
    gas = (await view.get())["gas"]
    checked = await view.send("check_bill", bill=NEW_BILL)
    assert (checked["tariffs"], checked["split"]) == ([], "2025-06-01")
    await view.send("save_bill", revision=gas["revision"], bill=NEW_BILL)
    first, second = (await view.get())["gas"]["tariffs"]
    assert (first["bill"], second["data"]["valid_from"], second["data"]["price"]) == (
        "2024-12-01/2025-02-28/3000.0", "2025-06-01", 0.1
    )


async def test_bill_that_cannot_be_stored(page) -> None:
    view = await page(tariff("2025-01-01", 0.1))
    gas = (await view.get())["gas"]
    for bill, error in (
        ({**NEW_BILL, "to": "2025-05-01"}, "bill_period"),
        ({**NEW_BILL, "to": "2026-05-01"}, "bill_not_over"),
        ({**NEW_BILL, "kwh": 100.0}, "bill_factor_out_of_range"),
        ({**NEW_BILL, "from": "2020-01-01"}, "bill_days_missing"),
        ({**NEW_BILL, "kwh": "much"}, "invalid"),
    ):
        answer = await view.send("save_bill", revision=gas["revision"], bill=bill)
        assert answer["errors"][0]["error"] == error, bill
    assert not (await view.get())["gas"]["bills"]


async def test_months_from_a_table(page) -> None:
    view = await page(tariff("2020-01-01", 0.1))
    table = await view.send("read_table", text="Monat;Heizung;Warmwasser\n08.2021;12,4;31,6\n2021-09;27,3;33,8\nfoo;1;2\n")
    assert table["months"] == [
        {"month": "2021-08", "heating": 12.4, "hot_water": 31.6}, {"month": "2021-09", "heating": 27.3, "hot_water": 33.8}
    ]
    assert table["problems"] == [{"line": 4, "error": "table_month", "cell": "foo"}]
    device = (await view.get())["gas"]["devices"][0]
    checked = await view.send("check_months", device_id=device["id"], months=table["months"])
    assert (checked["saved"], [m["month"] for m in checked["months"]]) == (False, ["2021-08", "2021-09"])
    saved = await view.send("save_months", device_id=device["id"], revision=device["revision"], months=table["months"])
    assert saved["saved"]
    device = (await view.get())["gas"]["devices"][0]
    august = next(m for year in device["years"] for m in year["months"] if m["month"] == "2021-08")
    assert august["heating"] == {"value": 12.4, "source": "entered", "entered": 12.4, "estimated_days": 31}
    # Change one, take another out; the revision says nobody else did.
    saved = await view.send(
        "save_months", device_id=device["id"], revision=device["revision"],
        months=[{"month": "2021-08", "heating": 20.5}], removed={"2021-09": ["heating", "hot_water"]},
    )
    assert saved["saved"]
    device = (await view.get())["gas"]["devices"][0]
    months = {m["month"]: m for year in device["years"] for m in year["months"]}
    assert (months["2021-08"]["heating"]["entered"], "2021-09" in months) == (20.5, False)
    old = await view.send("save_months", device_id=device["id"], revision="old", months=[])
    assert old["code"] == "changed"
    running = await view.send("check_months", device_id=device["id"], months=[{"month": "2025-12", "heating": 1}])
    assert running["errors"][0]["error"] == "gas_month_not_closed"


async def test_a_tariff_switched_to_a_bill(page) -> None:
    """It takes the bill that fits it best; a new date can make that another one."""
    old = {**OLD_BILL, "factor": 10.0}
    new = {**NEW_BILL, "factor": 9.0}
    view = await page(
        billed("2024-12-01", 0.1, old["kwh"], date(2024, 12, 1), date(2025, 2, 28), 10.0),
        billed("2025-06-01", 0.1, new["kwh"], date(2025, 6, 1), date(2025, 11, 30), 9.0),
        tariff("2025-11-20", 0.2),
    )
    gas = (await view.get())["gas"]
    third = gas["tariffs"][2]
    saved = await view.send("save_tariff", tariff=third["id"], revision=third["revision"], changes={"conversion": "bill"})
    assert saved["saved"]
    data = dict(view.setup.entry.subentries[third["id"]].data)
    assert data == {"valid_from": "2025-11-20", "price": 0.2, "standing_charge": 365.0, "bill": new}
    # Another date alone keeps its bill; asked for one again, it takes the one that fits.
    third = (await view.get())["gas"]["tariffs"][2]
    saved = await view.send("save_tariff", tariff=third["id"], revision=third["revision"], changes={"valid_from": "2025-03-01"})
    assert view.setup.entry.subentries[third["id"]].data["bill"] == new
    first, moved, second = (await view.get())["gas"]["tariffs"]
    saved = await view.send(
        "save_tariff", tariff=moved["id"], revision=moved["revision"],
        changes={"valid_from": "2024-12-15", "conversion": "bill"},
    )
    assert view.setup.entry.subentries[moved["id"]].data["bill"] == old


async def test_only_real_values(page) -> None:
    """Texts, NaN, infinite and "false" are no values: they would break the entry or switch raw commands on.

    JSON has no NaN; what a page sends for one is a text, or null.
    """
    view = await page(tariff("2025-01-01", 0.1))
    answer = await view.get()
    tariff_one = answer["gas"]["tariffs"][0]
    for changes in ({"price": "inf"}, {"price": "nan"}, {"standing_charge": "12"}, {"price": True}, {"z_number": 2}):
        wrong = await view.send("save_tariff", tariff=tariff_one["id"], revision=tariff_one["revision"], changes=changes)
        assert wrong["errors"][0]["error"] == "invalid", changes
    for changes in ({"allow_raw_commands": "false"}, {"allow_raw_commands": 1}, {"calorific_value": "nan"}, {"calorific_value": "1e999"}):
        wrong = await view.send("save_options", revision=answer["revision"], changes=changes)
        assert wrong["errors"][0]["error"] == "invalid", changes
    bill = await view.send("save_bill", revision=answer["gas"]["revision"], bill={**NEW_BILL, "kwh": "Infinity"})
    assert bill["errors"][0]["error"] == "invalid"
    assert "allow_raw_commands" not in view.setup.entry.options


async def test_a_bill_that_would_be_nowhere(page) -> None:
    """The only tariff begins after it and has a calorific value: nothing would use it."""
    view = await page(tariff("2025-08-01", 0.1))
    gas = (await view.get())["gas"]
    checked = await view.send("check_bill", bill=OLD_BILL)
    assert (checked["error"], checked["tariffs"]) == ("bill_no_tariff", [])
    refused = await view.send("save_bill", revision=gas["revision"], bill=OLD_BILL)
    assert refused["errors"][0]["error"] == "bill_no_tariff"


async def test_a_corrected_bill_stays_in_its_tariffs(page) -> None:
    view = await page(
        billed("2024-12-01", 0.1, OLD_BILL["kwh"], date(2024, 12, 1), date(2025, 2, 28), 10.0),
        billed("2025-06-01", 0.1, NEW_BILL["kwh"], date(2025, 6, 1), date(2025, 11, 30), 9.0),
    )
    gas = (await view.get())["gas"]
    shorter = {"kwh": 2400.0, "from": "2025-06-01", "to": "2025-07-31"}
    checked = await view.send("check_bill", bill=shorter, replaces="2025-06-01/2025-11-30/6000.0")
    assert (checked["tariffs"], checked["others"]) == (["2025-06-01"], [])
    await view.send("save_bill", revision=gas["revision"], bill=shorter, replaces="2025-06-01/2025-11-30/6000.0")
    first, second = (await view.get())["gas"]["tariffs"]
    assert (first["bill"], second["bill"]) == ("2024-12-01/2025-02-28/3000.0", "2025-06-01/2025-07-31/2400.0")


async def test_tariff_checks_of_the_dialog(page) -> None:
    view = await page(
        billed("2024-12-01", 0.1, OLD_BILL["kwh"], date(2024, 12, 1), date(2025, 2, 28), 10.0),
        billed("2025-06-01", 0.1, NEW_BILL["kwh"], date(2025, 6, 1), date(2025, 11, 30), 9.0),
    )
    gas = (await view.get())["gas"]
    second = gas["tariffs"][1]
    # A calorific value next to a bill: one of the two, as the dialog says.
    both = await view.send("save_tariff", tariff=second["id"], revision=second["revision"], changes={"calorific_value": 11.0})
    assert both["errors"][0] == {"setting": "calorific_value", "error": "choose_one", "placeholders": {}}
    # A new tariff takes the bill of its time, not that of the latest one.
    await view.send("save_tariff", revision=gas["revision"], changes={"valid_from": "2025-01-15", "price": 0.16})
    new, = (t for t in (await view.get())["gas"]["tariffs"] if t["data"]["valid_from"] == "2025-01-15")
    assert new["bill"] == "2024-12-01/2025-02-28/3000.0"


async def test_months_keep_the_rules_of_the_action(page) -> None:
    """The device now reports kWh, the diary is in m³: nothing is entered."""
    view = await page(tariff("2020-01-01", 0.1))
    device = (await view.get())["gas"]["devices"][0]
    view.setup.unit = "kilowattHour"
    await view.setup.poll(local(TODAY, 13))
    months = [{"month": "2021-08", "heating": 10.0}]
    saved = await view.send("save_months", device_id=device["id"], revision=device["revision"], months=months)
    assert saved["errors"][0]["error"] == "gas_unit_changed"
    checked = await view.send("check_months", device_id=device["id"], months=months)
    assert checked["errors"][0]["error"] == "gas_unit_changed"


async def test_ready_also_without_costs(page, hass_storage) -> None:
    """An unreadable diary works nothing out: the page must not wait for it."""
    hass_storage["vicare_extras.extras_entry.gas_diary"] = {"version": 1, "minor_version": 1, "key": "x", "data": {"devices": {"x": {}}}}
    view = await page(tariff("2025-01-01", 0.1))
    answer = await view.send("get")
    assert (answer["ready"], answer["loaded"], answer["gas"]["readable"]) == (True, True, False)


async def test_storing_needs_an_administrator(page, hass_ws_client, hass_read_only_access_token) -> None:
    view = await page()
    reader = await hass_ws_client(view.setup.hass, hass_read_only_access_token)
    await reader.send_json_auto_id(
        {"type": f"{DOMAIN}/settings/save_options", "revision": (await view.get())["revision"], "changes": {"allow_raw_commands": True}}
    )
    assert (await reader.receive_json())["error"]["code"] == "unauthorized"
    assert "allow_raw_commands" not in view.setup.entry.options


async def test_not_ready_before_the_entry_loads_again(page) -> None:
    """Right after storing, the costs are still those of before: the page must wait.

    Asked before the entry has loaded again, without a pass of the event loop.
    """
    from custom_components.vicare_extras import settings_page

    view = await page(tariff("2025-01-01", 0.1))
    hass, entry = view.setup.hass, view.setup.entry
    subentry, = entry.subentries.values()
    settings_page._store_tariff(hass, entry, subentry, {**subentry.data, "price": 0.2})
    right_away = settings_page.answer(hass, entry)
    assert (right_away["ready"], right_away["gas"]["tariffs"][0]["data"]["price"]) == (False, 0.2)
    await settle(hass)
    assert settings_page.answer(hass, entry)["ready"] is True
    # Storing the same again changes nothing, and nothing has to load.
    subentry, = entry.subentries.values()
    settings_page._store_tariff(hass, entry, subentry, dict(subentry.data))
    assert settings_page.answer(hass, entry)["ready"] is True


async def test_bill_check_while_the_entry_loads_again(page) -> None:
    """The tracker of before must not answer: another one has the diary now."""
    from custom_components.vicare_extras.cost_tracker import TrackerStopped
    from custom_components.vicare_extras.costs import Bill

    view = await page(tariff("2025-01-01", 0.1))
    tracker = view.setup.entry.runtime_data.gas
    await tracker.async_stop()
    with pytest.raises(TrackerStopped):
        await tracker.async_check_bill(view.setup.entry.runtime_data.data, Bill(6000.0, date(2025, 6, 1), date(2025, 11, 30)))
