"""The writable legionella entities through their platform actions (needs the test harness)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from homeassistant.exceptions import ServiceValidationError

from custom_components.vicare_extras.hygiene import F_HYGIENE, F_TEMP, F_TRIGGER

from .common import feature, num
from .test_init_hass import _features, _setup, _uid

NUMBER = {"type": "number", "required": True}


def _hygiene(enabled: bool = True, weekdays: list[str] | None = None) -> list[dict[str, Any]]:
    return [
        feature(
            F_HYGIENE,
            {"enabled": {"type": "boolean", "value": enabled}, "active": {"type": "boolean", "value": False}},
            commands={
                "setEnabled": {"isExecutable": True, "params": {"enabled": {"type": "boolean", "required": True}}},
                "activate": {"isExecutable": True, "params": {}},
            },
        ),
        feature(
            F_TEMP,
            {"value": num(60, "celsius")},
            commands={
                "setTemperature": {
                    "isExecutable": True,
                    "params": {
                        "targetTemperature": {**NUMBER, "constraints": {"min": 50, "max": 70, "stepping": 1}}
                    },
                }
            },
        ),
        feature(
            F_TRIGGER,
            {
                "startHour": num(3),
                "startMinute": num(0),
                "weekdays": {"type": "array", "value": ["Sat"] if weekdays is None else weekdays},
            },
            commands={
                "triggerDaily": {
                    "isExecutable": True,
                    "params": {
                        "startHour": {**NUMBER, "constraints": {"min": 0, "max": 23, "stepping": 1}},
                        "startMinute": {**NUMBER, "constraints": {"min": 0, "max": 50, "stepping": 10}},
                    },
                },
                "triggerOncePerWeek": {
                    "isExecutable": True,
                    "params": {
                        "startHour": {**NUMBER, "constraints": {"min": 0, "max": 23, "stepping": 1}},
                        "startMinute": {**NUMBER, "constraints": {"min": 0, "max": 50, "stepping": 10}},
                        "weekday": {
                            "type": "string",
                            "required": True,
                            "constraints": {"enum": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]},
                        },
                    },
                },
            },
        ),
    ]


async def _setup_hygiene(hass, monkeypatch, **kw: Any) -> SimpleNamespace:
    monkeypatch.setattr("custom_components.vicare_extras.commands.CONFIRM_DELAY", 0)
    entry, dev, _, registry = await _setup(hass, {}, features=[*_features(), *_hygiene(**kw)])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    calls: list[tuple[str, str, dict[str, Any]]] = []
    dev.api.setProperty = lambda *args: calls.append(args)
    entity = {
        platform: _uid(registry, platform, key)
        for platform, key in (
            ("switch", "dhw_hygiene_enabled"),
            ("button", "dhw_hygiene_activate"),
            ("number", "dhw_hygiene_temperature"),
            ("select", "dhw_hygiene_day"),
            ("time", "dhw_hygiene_time"),
        )
    }
    return SimpleNamespace(calls=calls, entity=entity)


async def _call(hass, domain: str, service: str, data: dict[str, Any]) -> None:
    await hass.services.async_call(domain, service, data, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_entities_show_the_feature_values(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    extras = await _setup_hygiene(hass, monkeypatch)
    assert hass.states.get(extras.entity["switch"]).state == "on"
    number = hass.states.get(extras.entity["number"])
    assert number.state == "60"
    assert (number.attributes["min"], number.attributes["max"], number.attributes["step"]) == (50, 70, 1)
    day = hass.states.get(extras.entity["select"])
    assert day.state == "sat"
    assert day.attributes["weekdays"] == ["sat"]
    assert hass.states.get(extras.entity["time"]).state == "03:00:00"


async def test_switch_button_and_number_send_their_commands(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    extras = await _setup_hygiene(hass, monkeypatch)
    await _call(hass, "switch", "turn_off", {"entity_id": extras.entity["switch"]})
    await _call(hass, "switch", "turn_on", {"entity_id": extras.entity["switch"]})
    await _call(hass, "button", "press", {"entity_id": extras.entity["button"]})
    await _call(hass, "number", "set_value", {"entity_id": extras.entity["number"], "value": 65})
    assert extras.calls == [
        (F_HYGIENE, "setEnabled", {"enabled": False}),
        (F_HYGIENE, "setEnabled", {"enabled": True}),
        (F_HYGIENE, "activate", {}),
        (F_TEMP, "setTemperature", {"targetTemperature": 65}),
    ]


async def test_day_and_time_set_the_trigger(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    extras = await _setup_hygiene(hass, monkeypatch)
    await _call(hass, "select", "select_option", {"entity_id": extras.entity["select"], "option": "daily"})
    await _call(hass, "select", "select_option", {"entity_id": extras.entity["select"], "option": "mon"})
    await _call(hass, "time", "set_value", {"entity_id": extras.entity["time"], "time": "04:30:00"})
    assert extras.calls == [
        (F_TRIGGER, "triggerDaily", {"startHour": 3, "startMinute": 0}),
        (F_TRIGGER, "triggerOncePerWeek", {"startHour": 3, "startMinute": 0, "weekday": "Mon"}),
        # The confirmation read the core's cache again, which still says Saturday.
        (F_TRIGGER, "triggerOncePerWeek", {"startHour": 4, "startMinute": 30, "weekday": "Sat"}),
    ]


async def test_daily_trigger_shows_daily(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    extras = await _setup_hygiene(hass, monkeypatch, weekdays=[])
    assert hass.states.get(extras.entity["select"]).state == "daily"


async def test_several_weekdays_show_no_option(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    extras = await _setup_hygiene(hass, monkeypatch, weekdays=["Mon", "Thu"])
    assert hass.states.get(extras.entity["select"]).state == "unknown"
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "time", "set_value", {"entity_id": extras.entity["time"], "time": "04:30:00"})
    assert err.value.translation_key == "hygiene_multiple_weekdays"
    assert extras.calls == []


async def test_trigger_needs_legionella_protection_on(extras_hass, monkeypatch) -> None:
    hass = extras_hass
    extras = await _setup_hygiene(hass, monkeypatch, enabled=False)
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, "select", "select_option", {"entity_id": extras.entity["select"], "option": "daily"})
    assert err.value.translation_key == "hygiene_disabled"
    assert extras.calls == []
