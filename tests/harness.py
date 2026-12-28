"""The helpers of the Home Assistant test harness, under one name for two packages.

`pytest-homeassistant` is the harness since Home Assistant 2026.11. Older
releases, such as the oldest one ViCare Extras supports, only have its
predecessor `pytest-homeassistant-custom-component`. Never install both: they
bring the same fixtures.
"""

from __future__ import annotations

import importlib.util

HAS_HARNESS = True

if importlib.util.find_spec("pytest_homeassistant") is not None:
    from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
    from pytest_homeassistant.components.recorder.common import async_wait_recording_done
elif importlib.util.find_spec("pytest_homeassistant_custom_component") is not None:
    from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
    from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done
else:
    HAS_HARNESS = False

__all__ = ["HAS_HARNESS", "MockConfigEntry", "async_fire_time_changed", "async_wait_recording_done"]
