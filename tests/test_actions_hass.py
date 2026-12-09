"""The holiday and schedule actions end to end (needs the test harness)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.vicare_extras.const import DOMAIN, VICARE_DOMAIN

from .common import feature
from .test_init_hass import IDENT, _features, _setup

HOLIDAY = "heating.operating.programs.holiday"
DHW_SCHEDULE = "heating.dhw.schedule"
CIRCUIT_SCHEDULE = "heating.circuits.0.heating.schedule"
DATE = {"type": "string", "required": True, "constraints": {"regEx": r"^\d{4}-\d{2}-\d{2}$"}}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _holiday(start: str = "", end: str = "", running: bool = False) -> dict[str, Any]:
    return feature(
        HOLIDAY,
        {
            "active": {"type": "boolean", "value": running},
            "start": {"type": "string", "value": start},
            "end": {"type": "string", "value": end},
        },
        commands={
            "schedule": {"isExecutable": True, "params": {"start": DATE, "end": DATE}},
            "changeEndDate": {"isExecutable": running, "params": {"end": DATE}},
            "unschedule": {"isExecutable": True, "params": {}},
        },
    )


def _schedule(name: str, modes: list[str], week: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return feature(
        name,
        {
            "active": {"type": "boolean", "value": True},
            "entries": {"type": "Schedule", "value": week},
        },
        commands={
            "setSchedule": {
                "isExecutable": True,
                "params": {
                    "newSchedule": {
                        "type": "Schedule",
                        "required": True,
                        "constraints": {
                            "maxEntries": 4,
                            "resolution": 10,
                            "modes": modes,
                            "defaultMode": "off",
                            "overlapAllowed": False,
                        },
                    }
                },
            },
            "resetDay": {
                "isExecutable": True,
                "params": {"day": {"type": "string", "required": True, "constraints": {"enum": DAYS}}},
            },
            "resetSchedule": {"isExecutable": True, "params": {}},
        },
    )


def _week(**days: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    return {day: days.get(day, []) for day in DAYS}


MONDAY = [{"start": "05:30", "end": "06:30", "mode": "on", "position": 0}]


@pytest.fixture
async def extras(extras_hass, monkeypatch) -> SimpleNamespace:
    """Set up with a holiday program and two schedules.

    `calls` collects the API writes; the confirmation refresh runs at once.
    """
    monkeypatch.setattr("custom_components.vicare_extras.commands.CONFIRM_DELAY", 0)
    features = [
        *_features(),
        _holiday(),
        _schedule(DHW_SCHEDULE, ["on"], _week(mon=MONDAY)),
        _schedule(CIRCUIT_SCHEDULE, ["normal", "comfort"], _week()),
    ]
    entry, dev, _, _ = await _setup(extras_hass, {}, features=features)
    assert await extras_hass.config_entries.async_setup(entry.entry_id)
    await extras_hass.async_block_till_done()
    calls: list[tuple[str, str, dict[str, Any]]] = []
    dev.api.setProperty = lambda *args: calls.append(args)
    return SimpleNamespace(calls=calls, dev=dev, coordinator=entry.runtime_data)


async def _replace(extras: SimpleNamespace, new: dict[str, Any]) -> None:
    """Put a feature into the core's cache and read it."""
    cache = extras.dev.api.service._cache["data"]
    cache[:] = [f for f in cache if f["feature"] != new["feature"]] + [new]
    await extras.coordinator.async_refresh()


async def _call(hass, service: str, data: dict[str, Any]) -> Any:
    result = await hass.services.async_call(
        DOMAIN, service, data, blocking=True, return_response=service == "get_schedule"
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    return result


async def _error(hass, service: str, data: dict[str, Any]) -> str:
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, service, data)
    return err.value.translation_key


async def test_set_and_cancel_holiday(extras_hass, extras) -> None:
    await _call(extras_hass, "set_holiday", {"program": "holiday", "start": "2027-01-02", "end": "2027-01-09"})
    await _call(extras_hass, "cancel_holiday", {"program": "holiday"})
    assert extras.calls == [
        (HOLIDAY, "schedule", {"start": "2027-01-02", "end": "2027-01-09"}),
        (HOLIDAY, "unschedule", {}),
    ]


async def test_holiday_end_before_start_is_refused(extras_hass, extras) -> None:
    data = {"program": "holiday", "start": "2027-01-09", "end": "2027-01-02"}
    assert await _error(extras_hass, "set_holiday", data) == "holiday_end_before_start"
    assert extras.calls == []


async def test_change_end_of_a_running_holiday(extras_hass, extras) -> None:
    await _replace(extras, _holiday("2027-01-02", "2027-01-09", running=True))
    await _call(extras_hass, "change_holiday_end", {"program": "holiday", "end": "2027-01-12"})
    assert extras.calls == [(HOLIDAY, "changeEndDate", {"end": "2027-01-12"})]


async def test_change_end_of_a_scheduled_holiday_schedules_it_again(extras_hass, extras) -> None:
    """changeEndDate only works while the program runs; before, it is scheduled again."""
    await _replace(extras, _holiday("2027-01-02", "2027-01-09"))
    await _call(extras_hass, "change_holiday_end", {"program": "holiday", "end": "2027-01-12"})
    assert extras.calls == [(HOLIDAY, "schedule", {"start": "2027-01-02", "end": "2027-01-12"})]
    data = {"program": "holiday", "end": "2027-01-01"}
    assert await _error(extras_hass, "change_holiday_end", data) == "holiday_end_before_start"


async def test_set_schedule_day_sends_the_whole_week(extras_hass, extras) -> None:
    await _call(
        extras_hass,
        "set_schedule_day",
        {"schedule": "dhw", "days": ["tue", "wed"], "entries": [{"start": "17:00", "end": "18:00"}]},
    )
    tuesday = [{"start": "17:00", "end": "18:00", "mode": "on", "position": 0}]
    assert extras.calls == [
        (DHW_SCHEDULE, "setSchedule", {"newSchedule": _week(mon=MONDAY, tue=tuesday, wed=tuesday)})
    ]


async def test_heating_schedule_defaults_to_mode_normal(extras_hass, extras) -> None:
    await _call(
        extras_hass,
        "set_schedule_day",
        {"schedule": "heating", "days": ["sat"], "entries": [{"start": "08:00", "end": "22:00"}]},
    )
    sent = extras.calls[0][2]["newSchedule"]
    assert sent["sat"] == [{"start": "08:00", "end": "22:00", "mode": "normal", "position": 0}]


async def test_schedule_without_a_default_mode_needs_one(extras_hass, extras) -> None:
    await _replace(extras, _schedule(DHW_SCHEDULE, ["top", "temp-2"], _week()))
    data = {"schedule": "dhw", "days": ["mon"], "entries": [{"start": "05:00", "end": "06:00"}]}
    assert await _error(extras_hass, "set_schedule_day", data) == "mode_required"
    assert extras.calls == []


async def test_copy_and_reset_schedule_days(extras_hass, extras) -> None:
    await _call(extras_hass, "copy_schedule_day", {"schedule": "dhw", "source_day": "mon", "target_days": ["fri"]})
    await _call(extras_hass, "reset_schedule_day", {"schedule": "dhw", "day": "mon"})
    await _call(extras_hass, "reset_schedule", {"schedule": "heating_circuit_0"})
    assert extras.calls == [
        (DHW_SCHEDULE, "setSchedule", {"newSchedule": _week(mon=MONDAY, fri=MONDAY)}),
        (DHW_SCHEDULE, "resetDay", {"day": "mon"}),
        (CIRCUIT_SCHEDULE, "resetSchedule", {}),
    ]


async def test_get_schedule_returns_the_week(extras_hass, extras) -> None:
    response = await _call(extras_hass, "get_schedule", {"schedule": "dhw"})
    assert response == {
        "feature": DHW_SCHEDULE,
        "active": True,
        "modes": ["on"],
        "default_mode": "off",
        "max_entries_per_day": 4,
        "resolution_minutes": 10,
        "entries": _week(mon=MONDAY),
        "summary": {day: "05:30–06:30" if day == "mon" else "–" for day in DAYS},
    }
    assert extras.calls == []


async def test_missing_schedule(extras_hass, extras) -> None:
    assert await _error(extras_hass, "get_schedule", {"schedule": "circulation"}) == "no_device_with_feature"


async def test_device_id_selects_the_device(extras_hass, extras) -> None:
    registry = dr.async_get(extras_hass)
    vicare_entry = extras_hass.config_entries.async_entries(VICARE_DOMAIN)[0]
    [device] = dr.async_entries_for_config_entry(registry, extras.coordinator.config_entry.entry_id)
    assert (VICARE_DOMAIN, IDENT) in device.identifiers
    await _call(extras_hass, "cancel_holiday", {"program": "holiday", "device_id": device.id})
    assert extras.calls == [(HOLIDAY, "unschedule", {})]

    other = registry.async_get_or_create(
        config_entry_id=vicare_entry.entry_id, identifiers={("other", "x")}, name="Other"
    )
    data = {"program": "holiday", "device_id": other.id}
    assert await _error(extras_hass, "cancel_holiday", data) == "not_vicare_device"
    data = {"program": "holiday", "device_id": "unknown"}
    assert await _error(extras_hass, "cancel_holiday", data) == "unknown_device_id"


async def test_several_devices_need_a_device_id(extras_hass, extras) -> None:
    first = extras.coordinator.data[IDENT]
    extras.coordinator.data["7633_dev_2"] = type(first)("7633_dev_2", first.model, dict(first.features))
    assert await _error(extras_hass, "cancel_holiday", {"program": "holiday"}) == "multiple_devices"


async def test_no_current_data(extras_hass, extras) -> None:
    extras.coordinator.data[IDENT].features.clear()
    assert await _error(extras_hass, "cancel_holiday", {"program": "holiday"}) == "no_current_data"


async def test_actions_need_a_loaded_entry(extras_hass, extras) -> None:
    entry = extras_hass.config_entries.async_entries(DOMAIN)[0]
    assert await extras_hass.config_entries.async_unload(entry.entry_id)
    assert await _error(extras_hass, "cancel_holiday", {"program": "holiday"}) == "not_loaded"
