"""The blueprint and the example for an offline device (needs the test harness)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
import json
from pathlib import Path
import shutil
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import pytest

from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import CoreState, HomeAssistant, ServiceCall
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util, yaml as yaml_util

from custom_components.vicare_extras.const import DOMAIN

from .harness import MockConfigEntry, async_fire_time_changed

ROOT = Path(__file__).parent.parent
PATH = "blueprints/automation/vicare_extras/device_offline.yaml"
URL = f"https://github.com/skornehl/ha-vicare-extras/blob/main/{PATH}"
SENSOR = "binary_sensor.my_room_control_connection"
NOTIFY = {"action": "notify.notify", "data": {"message": "{{ message }}"}}
OFFLINE = "My room control is offline."
CONNECTED = "My room control is connected again."

type Messages = list[str]
type Start = Callable[..., Awaitable[Messages]]


def _example() -> dict[str, Any]:
    """Return the example automation of docs/actions.md."""
    text = (ROOT / "docs" / "actions.md").read_text(encoding="utf-8")
    section = text.split("### Notification when a device is offline\n")[1]
    loaded = yaml_util.parse_yaml(section.split("```yaml\n")[1].split("```")[0])
    assert isinstance(loaded, dict)
    [automation] = loaded["automation"]
    return automation


async def _settle() -> None:
    """Let Home Assistant work; async_block_till_done() would wait for the waiting automation."""
    for _ in range(50):
        await asyncio.sleep(0)


async def _wait(hass: HomeAssistant, minutes: int) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=minutes, seconds=1))
    await _settle()


async def _set(hass: HomeAssistant, state: str) -> None:
    hass.states.async_set(SENSOR, state)
    await _settle()


@pytest.fixture
def start(hass: HomeAssistant, tmp_path: Path) -> Start:
    """Set up an automation with the sensor of a device and collect the messages."""
    folder = tmp_path / "blueprints" / "automation" / "skornehl"
    folder.mkdir(parents=True)
    shutil.copy(ROOT / PATH, folder)
    hass.config.config_dir = str(tmp_path)

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "invented")}, name="My room control"
    )
    entity = er.async_get(hass).async_get_or_create(
        "binary_sensor", DOMAIN, "invented", suggested_object_id="my_room_control_connection", device_id=device.id
    )
    assert entity.entity_id == SENSOR

    async def run(config: dict[str, Any] | None = None, state: str = STATE_ON, **inputs: Any) -> Messages:
        messages: Messages = []

        async def notify(call: ServiceCall) -> None:
            messages.append(call.data["message"])

        hass.services.async_register("notify", "notify", notify)
        hass.states.async_set(SENSOR, state)
        config = config or {
            "use_blueprint": {
                "path": "skornehl/device_offline.yaml",
                "input": {"connection_sensor": SENSOR, "notify_action": [NOTIFY], **inputs},
            }
        }
        assert await async_setup_component(hass, "automation", {"automation": [config]})
        await hass.async_block_till_done()
        [automation] = hass.states.async_all("automation")
        assert automation.state == STATE_ON
        return messages

    return run


def test_blueprint_is_valid() -> None:
    data = yaml_util.load_yaml_dict(str(ROOT / PATH))
    # Checks the header, the selectors and that every !input is defined.
    blueprint = Blueprint(data, expected_domain="automation", schema=AUTOMATION_BLUEPRINT_SCHEMA)
    assert blueprint.validate() is None
    header = data["blueprint"]
    assert header["name"] and header["description"]
    assert header["source_url"] == URL
    assert header["homeassistant"]["min_version"] == json.loads((ROOT / "hacs.json").read_text())["homeassistant"]
    required = {key for key, value in blueprint.inputs.items() if "default" not in value}
    assert required == {"connection_sensor", "notify_action"}
    assert blueprint.inputs["connection_sensor"]["selector"]["entity"]["filter"] == [
        {"integration": DOMAIN, "domain": ["binary_sensor"], "device_class": ["connectivity"]}
    ]
    # With another type the form could not be filled in.
    assert {key: next(iter(value["selector"])) for key, value in blueprint.inputs.items()} == {
        "connection_sensor": "entity",
        "offline_for": "duration",
        "notify_action": "action",
        "offline_message": "text",
        "notify_connected": "boolean",
        "connected_message": "text",
    }
    # Every used input exists and none is left over.
    assert blueprint.inputs.keys() == yaml_util.extract_inputs(
        {key: value for key, value in data.items() if key != "blueprint"}
    )


def test_import_link_in_the_docs() -> None:
    text = (ROOT / "docs" / "actions.md").read_text(encoding="utf-8")
    link = f"https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url={quote(URL, safe='')}"
    assert f"({link})" in text
    assert parse_qs(urlparse(link).query) == {"blueprint_url": [URL]}


@pytest.mark.parametrize("example", [False, True], ids=["blueprint", "example"])
async def test_offline_and_connected_again(hass: HomeAssistant, start: Start, example: bool) -> None:
    messages = await start(_example() if example else None)
    offline, connected = (
        ("The room control has been offline for 30 minutes.", "The room control is connected again.")
        if example
        else (OFFLINE, CONNECTED)
    )
    # Too short, and the time starts again after an outage.
    await _set(hass, STATE_OFF)
    await _wait(hass, 29)
    assert messages == []
    await _set(hass, STATE_ON)
    await _wait(hass, 31)
    await _set(hass, STATE_UNAVAILABLE)
    await _wait(hass, 24 * 60)
    assert messages == []

    await _set(hass, STATE_OFF)
    await _wait(hass, 30)
    assert messages == [offline]
    # An outage while the device is offline: no second message, however long it takes.
    await _set(hass, STATE_UNAVAILABLE)
    await _set(hass, STATE_OFF)
    await _wait(hass, 7 * 24 * 60)
    assert messages == [offline]

    await _set(hass, STATE_ON)
    assert messages == [offline, connected]
    await _set(hass, STATE_UNAVAILABLE)
    await _set(hass, STATE_ON)
    assert messages == [offline, connected]

    # And once more.
    await _set(hass, STATE_OFF)
    await _wait(hass, 30)
    await _set(hass, STATE_ON)
    assert messages == [offline, connected] * 2


async def test_own_time_and_texts(hass: HomeAssistant, start: Start) -> None:
    messages = await start(
        offline_for={"hours": 2, "minutes": 0, "seconds": 0},
        offline_message="Check {{ device }}",
        connected_message="Fine",
    )
    await _set(hass, STATE_OFF)
    await _wait(hass, 119)
    assert messages == []
    await _wait(hass, 120)
    assert messages == ["Check My room control"]
    await _set(hass, STATE_ON)
    assert messages == ["Check My room control", "Fine"]


async def test_without_a_message_when_connected_again(hass: HomeAssistant, start: Start) -> None:
    messages = await start(notify_connected=False)
    await _set(hass, STATE_OFF)
    await _wait(hass, 30)
    await _set(hass, STATE_UNAVAILABLE)
    await _set(hass, STATE_OFF)
    await _wait(hass, 30)
    assert messages == [OFFLINE]
    await _set(hass, STATE_ON)
    assert messages == [OFFLINE]
    await _set(hass, STATE_OFF)
    await _wait(hass, 30)
    assert messages == [OFFLINE] * 2


@pytest.mark.parametrize("example", [False, True], ids=["blueprint", "example"])
async def test_connected_again_during_the_notification(hass: HomeAssistant, start: Start, example: bool) -> None:
    """The action is free to choose and can take a while."""
    back = {"action": "test.device_is_back"}
    if example:
        config = _example()
        config["actions"].insert(1, back)
        messages = await start(config)
    else:
        messages = await start(notify_action=[NOTIFY, back])

    async def device_is_back(call: ServiceCall) -> None:
        hass.states.async_set(SENSOR, STATE_ON)

    hass.services.async_register("test", "device_is_back", device_is_back)
    await _set(hass, STATE_OFF)
    await _wait(hass, 30)
    assert len(messages) == 2
    assert "again" in messages[1]


@pytest.mark.parametrize(
    ("ready_before", "expected"), [(True, []), (False, [OFFLINE])], ids=["before", "after"]
)
async def test_restart_while_offline(
    hass: HomeAssistant, start: Start, ready_before: bool, expected: Messages
) -> None:
    """Whether the sensor is ready before or after the automations, as the docs say."""
    hass.set_state(CoreState.not_running)
    messages = await start(state=STATE_OFF if ready_before else STATE_UNAVAILABLE)
    await hass.async_start()
    await hass.async_block_till_done()
    if not ready_before:
        await _set(hass, STATE_OFF)
    await _wait(hass, 31)
    assert messages == expected
    await _set(hass, STATE_ON)
    assert messages == ([*expected, CONNECTED] if expected else [])
