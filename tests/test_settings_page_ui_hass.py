"""The settings page itself: served, registered, its texts, and tested in a browser (needs the test harness)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import tempfile
from typing import Any

import pytest

from homeassistant.components.frontend import DATA_PANELS, async_register_built_in_panel
from homeassistant.setup import async_setup_component

from custom_components.vicare_extras.const import DOMAIN
from custom_components.vicare_extras.settings_page import (
    PAGE_ELEMENT,
    PAGE_FILE,
    PAGE_PATH,
    PAGE_URL,
    PAGE_VERSION,
    _revision,
)
from custom_components.vicare_extras.texts import PAGE, TRANSLATIONS, read_page_texts

from .browser import BROWSER, HOME, run
from .gas_setup import local, settle, tariff
from .test_gas_bill_hass import billed
from .test_gas_tracker_hass import TODAY, Setup, _quiet_database, setup  # noqa: F401 - fixtures
from .test_settings_page_hass import Page, page  # noqa: F401 - fixtures
from .test_upgrade_1_8_0_hass import _WithPower

# Every version of the page with its file: a changed page needs a new version.
VERSIONS = {
    "1": "09d2835d770ef7257bce00fc3c803d78472dfee01bc724dfd2ae2ef9e24f867b",
    "2": "61647e5544d9115e618d4a157b26c5ba068d08bd93d268a7ef38e85eb71105b6",
    "3": "2bfc2b531362a4d4c5957b2e9871770dd6a978acc19bcb06782ae01ee351e94c",
    "4": "46eb825756ab0325fedff96bd9fb5791872f8be67965c9de2bc5f2448e814474",
    "5": "fdb6684a8d9f99d12c4d006402ca872f83e904da04e9095864b4fbfb894eab9f",
    "6": "072277629f330ea86cbce83cce9a212b75fb4d6a8e569c2cfa8b3d9d344a615d",
    "7": "374649d2115e3d78423fb44923332cede2b8e28833810374d6dace667ac2d01f",
    "8": "81775e7bc9007f74a3d97326e873b965269ae30db326a5cac2ffffa710033ff9",
    "9": "1a8b9094193010dc02e532d9d737297a6e2890ff56f3cc22d13e5acfc196b1eb",
}
TEST_PAGE = Path(__file__).parent / "page" / "page.test.html"
SCRIPT = PAGE_FILE.read_text("utf-8")


def test_a_changed_page_has_a_new_version() -> None:
    digest = hashlib.sha256(PAGE_FILE.read_bytes()).hexdigest()
    assert VERSIONS.get(PAGE_VERSION) == digest, (
        "The page changed: raise PAGE_VERSION in settings_page.py and in the page, "
        f"and add it here with {digest}"
    )
    assert f'const PAGE_VERSION = "{PAGE_VERSION}";' in SCRIPT
    assert PAGE_ELEMENT == f"vicare-extras-settings-{PAGE_VERSION}"


def test_text_never_becomes_html() -> None:
    """Names of devices come from elsewhere."""
    for way in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "srcdoc"):
        assert way not in SCRIPT


def test_every_text_of_the_page_is_there_and_used() -> None:
    """The tests in the browser look for missing ones, too."""
    named = set(re.findall(r'"([a-z][a-z_0-9]+)"', SCRIPT))
    tabs = json.loads(re.search(r"const TABS = (\[.*?\]);", SCRIPT)[1])
    named |= {f"tab_{tab}" for tab in tabs} | {f"source_{s}" for s in ("viessmann", "entered", "measured", "running")}
    # Errors and problems ViCare Extras names: the page looks them up.
    backend = (PAGE_FILE.parent.parent / "settings_page.py").read_text("utf-8")
    backend += (PAGE_FILE.parent.parent / "months_table.py").read_text("utf-8")
    named |= set(re.findall(r'"(table_[a-z]+)"', backend))
    named |= {f"error_{key}" for key in re.findall(r'_Wrong\([^,]+, "([a-z_]+)"', backend)}
    tariffs = (PAGE_FILE.parent.parent / "tariffs.py").read_text("utf-8")
    named |= {f"error_{key}" for key in re.findall(r'BillAnswer\(error="([a-z_]+)"', tariffs)}
    named |= {f"{key}_one" for key in named}
    for path in [TRANSLATIONS / "en.json", TRANSLATIONS / "de.json", TRANSLATIONS / "nl.json", TRANSLATIONS.parent / "strings.json"]:
        common = json.loads(path.read_text("utf-8"))["common"]
        keys = {key.removeprefix(PAGE) for key in common}
        assert keys <= named, (path.name, sorted(keys - named))
    english = read_page_texts("en")["text"]
    for language in ("de", "nl"):
        other = read_page_texts(language)["text"]
        assert other.keys() == english.keys()
        for key, text in english.items():
            assert set(re.findall(r"\{(\w+)\}", other[key])) == set(re.findall(r"\{(\w+)\}", text)), (language, key)


def test_every_error_of_vicare_extras_has_a_text() -> None:
    """What the commands answer, said in words on the page and not as a key."""
    code = "".join((PAGE_FILE.parent.parent / name).read_text("utf-8") for name in ("settings_page.py", "tariffs.py", "months_table.py"))
    problems = set(re.findall(r'"(table_[a-z]+)"', code))
    errors = set(re.findall(r'_Wrong\([^,]+, "([a-z_]+)"', code)) | set(re.findall(r'BillAnswer\(error="([a-z_]+)"', code))
    # What check_conversion answers: the commands pass it on as it is.
    errors |= set(re.findall(r'return \{CONF_[A-Z_]+: "([a-z_]+)"\}', code))
    assert {"bill_no_tariff", "bill_days_missing", "table_ambiguous", "table_columns", "conversion_missing", "factor_out_of_range"} <= errors | problems
    for language in ("en", "de", "nl"):
        texts = read_page_texts(language)
        assert not [p for p in problems if p not in texts["text"]], language
        missing = [e for e in errors if f"error_{e}" not in texts["text"] and e not in texts["error"]]
        assert not missing, (language, missing)


def test_texts_in_the_language_of_the_user() -> None:
    german, english = read_page_texts("de-AT"), read_page_texts("xx")
    assert (german["text"]["tab_months"], english["text"]["tab_months"]) == ("Alte Monate", "Old months")
    # The labels and errors of the dialog.
    assert german["label"]["tariff"]["price"] == "Arbeitspreis"
    # The same setting, said for where it is: empty in the options takes the sensors away.
    assert "Leave empty to remove" in english["help"]["options"]["calorific_value"]
    assert "Leave empty to remove" not in english["help"]["tariff"]["calorific_value"]
    assert german["error"]["date_exists"] == "Es gibt schon einen Tarif ab diesem Datum."
    assert "Only closed months" in english["error"]["gas_month_not_closed"]


def _panel(hass) -> Any:
    return hass.data.get(DATA_PANELS, {}).get(PAGE_PATH)


@pytest.fixture
def frontend(setup):  # noqa: F811
    """The tests have no build of the frontend; registering the page works without it."""
    setup.hass.config.components.add("frontend")


async def test_the_page_is_there_for_administrators(frontend, page) -> None:  # noqa: F811
    view = await page()
    panel = _panel(view.setup.hass)
    assert panel is not None and panel.require_admin is True
    # In no sidebar.
    assert panel.sidebar_title is None
    custom = panel.config["_panel_custom"]
    assert (custom["module_url"], custom["name"]) == (f"{PAGE_URL}?v={PAGE_VERSION}", PAGE_ELEMENT)
    # Loading again keeps it: whoever is on it stays there.
    assert await view.setup.hass.config_entries.async_reload(view.setup.entry.entry_id)
    await settle(view.setup.hass)
    assert _panel(view.setup.hass) is panel
    assert await view.setup.hass.config_entries.async_remove(view.setup.entry.entry_id)
    await settle(view.setup.hass)
    assert _panel(view.setup.hass) is None


async def test_set_up_while_the_server_runs(frontend, setup, hass_ws_client, caplog) -> None:  # noqa: F811
    """Added after Home Assistant started, then removed and added again: the page is served and shown."""
    assert await async_setup_component(setup.hass, "http", {})
    setup.hass.http.app._router.freeze = lambda: None  # noqa: SLF001 - as Home Assistant's server does at its start
    await hass_ws_client(setup.hass)
    await setup.start(tariff("2025-01-01"))
    assert _panel(setup.hass) is not None
    assert await setup.hass.config_entries.async_remove(setup.entry.entry_id)
    await settle(setup.hass)
    assert _panel(setup.hass) is None
    await setup.start(tariff("2025-01-01"))
    assert _panel(setup.hass) is not None
    assert "Could not set up the settings page" not in caplog.text


async def test_works_without_its_page(frontend, setup, caplog) -> None:  # noqa: F811
    """A panel of somebody else under the same address: ViCare Extras runs, the page is not there."""
    async_register_built_in_panel(setup.hass, "lovelace", "Mine", frontend_url_path=PAGE_PATH)
    await setup.start(tariff("2025-01-01"))
    assert "Could not set up the settings page" in caplog.text
    assert setup.state("gas_cost_previous_day").state == "7.0"
    assert _panel(setup.hass).component_name == "lovelace"


@pytest.mark.skipif(BROWSER is None, reason="needs Chromium")
async def test_the_page_in_a_browser(frontend, page) -> None:  # noqa: F811
    """The tests in tests/page, with what ViCare Extras really answers."""
    view = await page(tariff("2024-01-01", 0.09), billed("2025-01-01", 0.1, 5000.0, factor=10.0))
    answer = await view.get()
    answer["gas"]["devices"][0]["name"] = "<b>Boiler</b>"
    # The same boiler with its auxiliary power and an electricity tariff: both kinds.
    view.setup.house = _WithPower(view.setup.house)
    await view.setup.poll(local(TODAY, 14))
    await view.client.send_json_auto_id(
        {
            "type": f"{DOMAIN}/settings/save_tariff",
            "kind": "electricity",
            "revision": _revision([]),
            "changes": {"valid_from": "2024-01-01", "price": 0.28},
        }
    )
    assert (await view.client.receive_json())["result"]["saved"]
    await settle(view.setup.hass)
    both = await view.get()
    # Invented: a sensor with a price, and a meter of the device.
    both["electricity"]["price_sensors"] = [{"id": "sensor.test_price", "name": "Spot price"}]
    both["electricity"]["meters"] = [
        {"device": "Heat pump", "meter": "Heat pump energy", "rod_meter": None, "rod_in_meter": True, "since": "2025-12-11"}
    ]
    texts = {language: read_page_texts(language) for language in ("en", "de")}
    custom = _panel(view.setup.hass).config["_panel_custom"]
    data = json.dumps({"answer": answer, "both": both, "texts": texts, "element": custom["name"]}).replace("</", "<\\/")
    script = PAGE_FILE.as_uri() + custom["module_url"].removeprefix(PAGE_URL)
    HOME.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HOME) as folder:
        file = Path(folder) / "page.html"
        page_html = TEST_PAGE.read_text("utf-8").replace("__SCRIPT_NEXT__", f"{PAGE_FILE.as_uri()}?v=next")
        file.write_text(page_html.replace("__SCRIPT__", script).replace("__DATA__", data), "utf-8")
        results = await view.setup.hass.async_add_executor_job(run, file)
    failed = [f"{r['name']}: {r['detail'][:1500]}" for r in results if not r["ok"]]
    assert not failed, "\n\n".join(failed)
    assert len(results) >= 30
    assert DOMAIN in SCRIPT


async def _reconfigure(hass, entry, **user_input: Any) -> Any:
    flow = hass.config_entries.flow
    form = await flow.async_init(DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id})
    assert form["step_id"] == "reconfigure"
    shown = {str(key): key.default() for key in form["data_schema"].schema}
    result = await flow.async_configure(form["flow_id"], {**shown, **user_input})
    await settle(hass)
    return shown, result


def _gear(hass) -> str | None:
    """What the gear of ViCare Extras opens: the page, or None for the dialog."""
    panels = hass.data.get(DATA_PANELS, {}).items()
    return next((path for path, panel in panels if panel.config_panel_domain == DOMAIN), None)


async def test_the_gear_opens_the_page_and_can_open_the_dialog_again(frontend, page) -> None:  # noqa: F811
    view = await page()
    hass, entry = view.setup.hass, view.setup.entry
    assert _gear(hass) == PAGE_PATH
    shown, result = await _reconfigure(hass, entry, settings_page=False)
    assert (shown, result["reason"]) == ({"settings_page": True}, "reconfigure_successful")
    assert entry.data["settings_page"] is False and _gear(hass) is None
    # The page is still there for whoever knows its address, and the options dialog is back.
    assert _panel(hass) is not None
    options = await hass.config_entries.options.async_init(entry.entry_id)
    assert options["step_id"] == "init"
    hass.config_entries.options.async_abort(options["flow_id"])
    # Also after loading again.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await settle(hass)
    assert _gear(hass) is None
    await _reconfigure(hass, entry, settings_page=True)
    assert _gear(hass) == PAGE_PATH


async def test_reconfigure_without_the_page(setup) -> None:  # noqa: F811
    """Without a frontend the gear opens the dialog, and the switch can be set all the same."""
    await setup.start()
    assert _gear(setup.hass) is None
    _, result = await _reconfigure(setup.hass, setup.entry, settings_page=False)
    assert result["reason"] == "reconfigure_successful"
    assert setup.entry.data["settings_page"] is False
