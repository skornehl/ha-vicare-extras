"""The repair about new data points (needs the test harness)."""

from __future__ import annotations

import logging
from urllib.parse import parse_qs, urlsplit

import pytest

from homeassistant.components.repairs import DOMAIN as REPAIRS_DOMAIN, repairs_flow_manager
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component

from custom_components.vicare_extras.const import DOMAIN
from custom_components.vicare_extras.datapoint_catalog import Catalog
from custom_components.vicare_extras.datapoint_report import ISSUE_NEW_DATAPOINTS, datapoints_store

from .common import feature, num
from .test_init_hass import _core_device, _features, _setup

FLOOR = "heating.circuits.{n}.sensors.temperature.floor value"
STEAM = "heating.steam value"


def _floor() -> dict:
    return feature("heating.circuits.0.sensors.temperature.floor", {"value": num(24, "celsius")})


def _steam() -> dict:
    return feature("heating.steam", {"value": num(3)})


async def _load(hass, entry) -> None:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def _reload(hass, entry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def _report(hass, entry, dev, *new: dict) -> None:
    """The device reports these features on top of the known ones."""
    dev.api.service._cache["data"] = [*_features(), *new]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def _issue(hass) -> ir.IssueEntry | None:
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_NEW_DATAPOINTS)
    return issue if issue is not None and issue.active else None


def _ignore(hass) -> None:
    ir.async_get(hass).async_ignore(DOMAIN, ISSUE_NEW_DATAPOINTS, True)


def _open(entry) -> set[str]:
    return entry.runtime_data.datapoints.open_keys()


async def _start_fix(hass):
    assert await async_setup_component(hass, REPAIRS_DOMAIN, {})
    manager = repairs_flow_manager(hass)
    issue = {"issue_id": ISSUE_NEW_DATAPOINTS}
    return manager, await manager.async_init(DOMAIN, context=dict(issue), data=dict(issue))


async def test_no_new_data_point_no_repair(extras_hass) -> None:
    hass = extras_hass
    entry, dev, _, _ = await _setup(hass, {})
    await _load(hass, entry)
    assert _issue(hass) is None
    # No data at all is not news either.
    dev.api.service._cache = None
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert _issue(hass) is None
    assert await datapoints_store(hass, entry.entry_id).async_load() is None


async def test_the_repair_shows_the_report_and_done_ends_it(extras_hass) -> None:
    hass = extras_hass
    entry, dev, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    issue = _issue(hass)
    assert issue.is_fixable and not issue.is_persistent
    assert issue.translation_placeholders == {"count": "1"}

    manager, result = await _start_fix(hass)
    assert result["type"] is FlowResultType.FORM
    shown = result["description_placeholders"]
    # The link carries the report the repair shows.
    assert parse_qs(urlsplit(shown["url"]).query)["body"] == [shown["report"]]
    assert "E3 Vitodens 200:\n  heating.circuits.{n}.sensors.temperature.floor: value [number] = 24 (unit: celsius)\n" in shown["report"]
    # Not the gateway.
    assert "7633" not in shown["report"] + shown["url"]

    # Another one comes in while the form is open: it is shown first.
    await _report(hass, entry, dev, _floor(), _steam())
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.FORM
    assert "heating.steam" in result["description_placeholders"]["report"]
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert _issue(hass) is None

    # Not again: gone and back, and after a restart.
    await _report(hass, entry, dev)
    await _report(hass, entry, dev, _floor(), _steam())
    assert _issue(hass) is None
    await _reload(hass, entry)
    assert _issue(hass) is None
    assert entry.runtime_data.datapoints.done == {FLOOR, STEAM}


async def test_a_changed_value_is_no_news_and_is_not_stored(extras_hass, hass_storage) -> None:
    hass = extras_hass
    floor = _floor()
    floor["properties"]["value"]["value"] = 24.75
    entry, dev, _, _ = await _setup(hass, {}, features=[*_features(), floor])
    await _load(hass, entry)

    def stored() -> dict:
        return hass_storage[datapoints_store(hass, entry.entry_id).key]["data"]

    names = {"open": {"E3 Vitodens 200": {FLOOR: "number"}}, "done": []}
    assert stored() == names
    manager, result = await _start_fix(hass)
    assert "= 24.75 (unit: celsius)" in result["description_placeholders"]["report"]

    # Whoever opens the repair again sees the value of that moment.
    floor["properties"]["value"]["value"] = 26.25
    await _report(hass, entry, dev, floor)
    assert _issue(hass).translation_placeholders == {"count": "1"}
    _, again = await _start_fix(hass)
    for shown in again["description_placeholders"].values():
        assert "26.25" in shown and "24.75" not in shown
    assert stored() == names

    # The new value does not bring the form back either, nor a repair that is done.
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    floor["properties"]["value"]["value"] = 28.25
    await _report(hass, entry, dev, floor)
    await _reload(hass, entry)
    assert _issue(hass) is None
    assert stored() == {"open": {}, "done": [FLOOR]}


async def test_without_current_data_only_the_name_is_reported(extras_hass) -> None:
    hass = extras_hass
    entry, dev, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    await _report(hass, entry, dev)
    _, result = await _start_fix(hass)
    assert "floor: value [number]\n" in result["description_placeholders"]["report"]


async def test_it_stays_while_the_data_is_gone(extras_hass) -> None:
    hass = extras_hass
    entry, dev, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    await _report(hass, entry, dev)
    assert _issue(hass) is not None
    await _reload(hass, entry)
    assert _open(entry) == {FLOOR}
    assert _issue(hass).translation_placeholders == {"count": "1"}
    # A second one joins the open repair.
    await _report(hass, entry, dev, _steam())
    assert _open(entry) == {FLOOR, STEAM}
    assert _issue(hass).translation_placeholders == {"count": "2"}


async def test_ignored_stays_ignored(extras_hass) -> None:
    hass = extras_hass
    entry, dev, core, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    _ignore(hass)
    await _report(hass, entry, dev)
    await _report(hass, entry, dev, _floor())
    await _reload(hass, entry)
    assert _issue(hass).dismissed_version is not None

    # The same data point on another device is no news.
    other = _core_device([*_features(), _floor()], core)
    other.serial = "dev-2"
    other.config.getModel = lambda: "E3_Vitocal"
    hass.config_entries.async_entries("vicare")[0].runtime_data.devices.append(other)
    await _report(hass, entry, dev, _floor())
    assert set(entry.runtime_data.datapoints.open) == {"E3 Vitodens 200", "E3 Vitocal"}
    assert _issue(hass).dismissed_version is not None

    # Another data point is: a new repair with only that one.
    await _report(hass, entry, dev, _floor(), _steam())
    assert _issue(hass).dismissed_version is None
    assert _open(entry) == {STEAM}
    await _reload(hass, entry)
    assert _open(entry) == {STEAM}
    assert _issue(hass).dismissed_version is None


async def test_confirming_leaves_no_gap_for_another_one(extras_hass, monkeypatch) -> None:
    """Home Assistant deletes the issue after the flow, whatever it lists by then."""
    hass = extras_hass
    entry, dev, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    manager, result = await _start_fix(hass)
    save = Store.async_save

    async def slow_save(self, data):
        if self.key.endswith(".datapoints") and STEAM not in str(data):
            dev.api.service._cache["data"].append(_steam())
            await entry.runtime_data.async_refresh()
        await save(self, data)

    monkeypatch.setattr(Store, "async_save", slow_save)
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert _open(entry) == {STEAM}
    assert _issue(hass) is not None


async def test_ignored_and_known_for_a_while(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    _ignore(hass)
    with monkeypatch.context() as patch:
        patch.setattr(Catalog, "knows", lambda self, key: True)
        await _reload(hass, entry)
        assert _issue(hass) is None
    await _reload(hass, entry)
    assert _issue(hass) is None


@pytest.mark.parametrize("stored", [{"open": ["x"], "done": []}, {"open": None, "done": []}, {"done": []}, ["x"]])
async def test_a_damaged_file_starts_anew(extras_hass, stored) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await datapoints_store(hass, entry.entry_id).async_save(stored)
    await _load(hass, entry)
    assert _open(entry) == {FLOOR}


async def test_an_update_that_knows_it_closes_the_repair(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    assert _issue(hass) is not None
    monkeypatch.setattr(Catalog, "knows", lambda self, key: True)
    await _reload(hass, entry)
    assert _issue(hass) is None
    assert _open(entry) == set()


async def test_a_triaged_data_point_closes_the_repair(extras_hass) -> None:
    """Reported by an older version, in the list since."""
    hass = extras_hass
    pressure = feature("heating.configuration.pressure.total", {"gaugeScaleLimit": {"type": "any", "value": None}})
    entry, dev, _, _ = await _setup(hass, {}, features=[*_features(), pressure])
    stored = {"E3 Vitodens 200": {"heating.configuration.pressure.total gaugeScaleLimit": "unknown"}}
    await datapoints_store(hass, entry.entry_id).async_save({"open": stored, "done": []})
    await _load(hass, entry)
    assert _issue(hass) is None
    assert _open(entry) == set()
    # Another property of the same feature is still reported.
    pressure["properties"]["fooBar"] = num()
    await _report(hass, entry, dev, pressure)
    assert _issue(hass) is not None
    assert _open(entry) == {"heating.configuration.pressure.total fooBar"}


async def test_unload_and_removal(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    manager, result = await _start_fix(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert _issue(hass) is None
    result = await manager.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "nothing_to_report"

    await _load(hass, entry)
    _ignore(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    # Still there, or it would forget that it is ignored.
    assert _issue(hass) is not None
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert _issue(hass) is None
    assert await datapoints_store(hass, entry.entry_id).async_load() is None


@pytest.mark.parametrize("broken", ["new_datapoints", "load_catalog"])
async def test_a_failure_leaves_the_integration_running(extras_hass, monkeypatch, caplog, broken) -> None:
    hass = extras_hass
    caplog.set_level(logging.DEBUG, "custom_components.vicare_extras")

    def fail(*args):
        raise ValueError("broken on purpose")

    monkeypatch.setattr(f"custom_components.vicare_extras.datapoint_report.{broken}", fail)
    entry, _, _, _ = await _setup(hass, {}, features=[*_features(), _floor()])
    await _load(hass, entry)
    assert _issue(hass) is None
    assert "Could not look for new data points" in caplog.text
    assert entry.runtime_data.data
