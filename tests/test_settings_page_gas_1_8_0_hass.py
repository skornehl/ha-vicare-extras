"""The settings page of a gas boiler that also reports its auxiliary power.

What it shows of gas is what 1.8.0 showed, before electricity was on the page:
tests/fixtures/page_gas_1_8_0.json was written by 1.8.0 itself, with
RECORD_1_8_0=1. Only invented values.
"""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
from typing import Any

from .gas_setup import tariff
from .test_gas_bill_hass import billed
from .test_gas_tracker_hass import _quiet_database, setup  # noqa: F401 - fixtures
from .test_settings_page_hass import page  # noqa: F401 - fixture
from .test_upgrade_1_8_0_hass import _WithPower

FIXTURE = Path(__file__).parent / "fixtures" / "page_gas_1_8_0.json"


def _gas(answer: dict[str, Any]) -> dict[str, Any]:
    """Without what is new, and without what differs from one run to the next."""
    out = {key: value for key, value in answer.items() if key not in ("page_version", "entry_id", "electricity")}
    for device in out["gas"]["devices"]:
        device["id"] = "device"
    return out


async def test_gas_is_shown_as_in_1_8_0(setup, page) -> None:  # noqa: F811
    setup.house = _WithPower(setup.house)
    view = await page(
        tariff("2024-01-01", 0.09), billed("2025-01-01", 0.1, 5000.0, date(2024, 12, 1), date(2025, 2, 28), factor=10.0)
    )
    shown = _gas(await view.get())
    if os.environ.get("RECORD_1_8_0"):
        FIXTURE.write_text(json.dumps(shown, sort_keys=True) + "\n", "utf-8")
    assert shown == json.loads(FIXTURE.read_text("utf-8"))
