"""Names of 1.6.0 that the README or a user may rely on (needs the test harness)."""

from __future__ import annotations

import pytest

from homeassistant.exceptions import HomeAssistantError

from custom_components.vicare_extras.cost_kinds import GAS_COSTS
from custom_components.vicare_extras.diary import async_load_diary

DIARY = "vicare_extras.extras_entry.gas_diary"


async def test_names_of_1_6_0(hass, hass_storage) -> None:
    hass_storage[DIARY] = {"version": 1, "minor_version": 1, "key": DIARY, "data": {"devices": {"x": {}}}}
    with pytest.raises(HomeAssistantError) as error:
        await async_load_diary(hass, "extras_entry", GAS_COSTS)
    assert error.value.translation_key == "gas_diary_unreadable"
    assert (GAS_COSTS.subentry_type, GAS_COSTS.import_option) == ("gas_tariff", "import_gas_statistics")
