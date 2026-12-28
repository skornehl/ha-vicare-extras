"""What fails a test because Home Assistant reports a call of ViCare Extras (needs the test harness)."""

from __future__ import annotations

import logging

import pytest

from homeassistant.helpers import frame
from homeassistant.loader import async_get_integration

from . import deprecations
from .deprecations import DOMAIN


async def test_a_report_about_vicare_extras_is_found(extras_hass) -> None:
    await async_get_integration(extras_hass, DOMAIN)
    frame.report_usage("calls something old", integration_domain=DOMAIN)
    [report] = deprecations.take()
    assert "calls something old" in report


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("The deprecated constant OLD was used from vicare_extras. It will be removed in HA Core 2027.12.", True),
        ("Detected blocking call to open by custom integration 'vicare_extras'", True),
        (
            "Entity number.a (<class 'custom_components.vicare_extras.hygiene.HygieneTemperature'>) is using native "
            "unit of measurement 'degC'. This will stop working in Home Assistant 2027.5",
            True,
        ),
        ("Ignoring request to link entity from integration vicare_extras to device abc: composite device", True),
        ("The deprecated constant OLD was used from another. It will be removed in HA Core 2027.12.", False),
        ("Detected that custom integration 'another' calls something old", False),
        ("Setup of vicare_extras is taking over 10 seconds.", False),
        (
            "Updating state for sensor.a (<class 'custom_components.vicare_extras.sensor.A'>) took 0.450 seconds. "
            "Please create a bug report at https://example.com",
            False,
        ),
    ],
)
def test_only_reports_about_vicare_extras(text: str, found: bool) -> None:
    logging.getLogger("homeassistant.helpers").warning(text)
    assert deprecations.take() == ([text] if found else [])
