"""The electricity tab of a heat pump with fixed tariffs, as 1.9.0 showed it.

tests/fixtures/page_electricity_1_9_0.json was written by 1.9.0 itself, with
RECORD_1_9_0=1. Whatever the page learns later, an installation with fixed
prices and no meter reads the same: every value 1.9.0 showed is still there
and unchanged. Only invented values.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .test_electricity_costs_hass import TARIFFS
from .test_gas_tracker_hass import _quiet_database  # noqa: F401 - fixture
from .test_settings_page_electricity_hass import clock, open_page  # noqa: F401 - fixtures

FIXTURE = Path(__file__).parent / "fixtures" / "page_electricity_1_9_0.json"


def _shown(answer: dict[str, Any]) -> dict[str, Any]:
    """Without what differs from one run to the next."""
    out = {key: value for key, value in answer.items() if key not in ("page_version", "entry_id")}
    for device in out["electricity"]["devices"]:
        device["id"] = "device"
    out["electricity"]["without_gas"] = len(out["electricity"]["without_gas"])
    return out


def _as_then(now: Any, then: Any) -> Any:
    """`now` without the keys that `then` did not have."""
    if isinstance(then, dict) and isinstance(now, dict):
        return {key: _as_then(value, then[key]) if key in then else value for key, value in now.items() if key in then}
    if isinstance(then, list) and isinstance(now, list) and len(then) == len(now):
        return [_as_then(value, old) for value, old in zip(now, then, strict=True)]
    return now


async def test_electricity_is_shown_as_in_1_9_0(open_page) -> None:  # noqa: F811
    view = await open_page("heat_pump", *TARIFFS)
    shown = _shown(await view.get())
    if os.environ.get("RECORD_1_9_0"):
        FIXTURE.write_text(json.dumps(shown, sort_keys=True) + "\n", "utf-8")
    then = json.loads(FIXTURE.read_text("utf-8"))
    assert _as_then(shown, then) == then
