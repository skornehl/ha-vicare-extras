"""Test setup.

Tests import the integration as `custom_components.vicare_extras`. Files
named `test_*_hass.py` need the Home Assistant test harness (harness.py,
installed in CI); without it they are skipped so the pure logic tests also
run against a plain Home Assistant.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from . import deprecations
from .harness import HAS_HARNESS

collect_ignore_glob = [] if HAS_HARNESS else ["test_*_hass.py"]

deprecations.watch()


@pytest.fixture(autouse=True)
def no_deprecated_calls() -> Iterator[None]:
    """Fail when Home Assistant reports a call of ViCare Extras as deprecated."""
    yield
    if reports := deprecations.take():
        pytest.fail("Home Assistant reports ViCare Extras:\n" + "\n".join(reports), pytrace=False)


if HAS_HARNESS:

    @pytest.fixture
    def extras_hass(hass, enable_custom_integrations):
        """A hass instance that loads integrations from custom_components."""
        return hass
