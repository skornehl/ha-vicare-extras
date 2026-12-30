"""Values that are no finite numbers in a running Home Assistant (needs the test harness). All numbers are invented."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from typing import Any

import pytest

from homeassistant.components.recorder.models import StatisticData, StatisticMeanType, StatisticMetaData
from homeassistant.components.recorder.statistics import async_add_external_statistics
from homeassistant.const import STATE_UNKNOWN

from custom_components.vicare_extras.const import CONF_IMPORT_GAS, DOMAIN

from .common import feature, num
from .gas_setup import add_gas_statistic, local, rows, tariff
from .test_gas_tracker_hass import DIARY, TODAY, TOTAL, _quiet_database, setup  # noqa: F401 - fixtures
from .test_init_hass import IDENT, _features, _hygiene_features, _setup, _uid

BAD = [math.nan, math.inf, -math.inf, "text", "", [5], {"a": 5}, True, None]
GENERIC = "x_heating_new"


def _report(value: Any, count: float) -> list[dict[str, Any]]:
    """Features with `value` in them, between others that show `count`."""
    hygiene = _hygiene_features()
    hygiene[1]["properties"]["value"]["value"] = value
    hygiene[2]["properties"]["startHour"]["value"] = value
    boiler, *others = _features()
    boiler["properties"]["value"]["value"] = value
    others[-1]["properties"]["currentDay"]["value"] = value
    return [
        feature("heating.boiler.temperature.current", {"value": num(count, "celsius")}),
        boiler,
        *others,
        *hygiene,
        feature("heating.new", {
            "first": num(count, "celsius"),
            "number": num(value, "celsius"),
            "list": {"type": "array", "value": value},
            "zlast": num(count, "celsius"),
        }),
        feature("heating.sensors.temperature.hydraulicSeparator", {"value": num(count, "celsius")}),
    ]


@pytest.mark.parametrize("bad", BAD)
async def test_a_bad_value_costs_no_other_entity_its_update(extras_hass, caplog, bad) -> None:
    hass = extras_hass
    entry, dev, _, registry = await _setup(hass, {"calorific_value": 11.5}, features=_report(5, 40))
    keys = {name: f"{GENERIC}_{name}" for name in ("first", "number", "list", "zlast")}
    for key in keys.values():
        # They are off by default.
        registry.async_get_or_create("sensor", DOMAIN, f"{IDENT}-extras-{key}", config_entry=entry)
    dev.api.service._cache["data"][-2]["properties"]["list"]["value"] = [1, 2]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    def state(key: str, platform: str = "sensor") -> str:
        return hass.states.get(_uid(registry, platform, key)).state

    assert (state(keys["number"]), state(keys["list"]), state("dhw_hygiene_temperature", "number")) == ("5", "2", "5")

    dev.api.service._cache = {"data": _report(bad, 41)}
    dev.api.service._cacheTime = datetime.now()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert {state(k) for k in ("hydraulic_separator_temperature", keys["first"], keys["zlast"])} == {"41"}
    assert {state(k) for k in ("boiler_target_temperature", "gas_energy_heating_currentDay", keys["number"])} == {
        STATE_UNKNOWN
    }
    assert state(keys["list"]) == ("1" if isinstance(bad, (list, dict)) else STATE_UNKNOWN)
    assert state("dhw_hygiene_temperature", "number") == STATE_UNKNOWN
    assert state("dhw_hygiene_time", "time") == STATE_UNKNOWN
    assert state("dhw_hygiene_enabled", "switch") == "on"
    assert [r.getMessage() for r in caplog.records if r.levelname == "ERROR"] == []
    assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
async def test_costs_go_on_after_a_bad_day(setup, hass_storage, caplog, bad) -> None:  # noqa: F811
    """A day that is no number is left out, and the diary can be read after the next start."""
    report = setup.boiler.report

    def with_a_bad_day(features, now, device=0) -> None:
        for item in features:
            item["properties"]["day"]["value"][3] = bad
        report(features, now, device)

    setup.boiler.report = with_a_bad_day
    await setup.start(tariff("2025-01-01"))
    assert setup.state("gas_cost_previous_day").state == "7.0"
    assert setup.state("gas_cost_previous_month").state == "180.0"
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    days = hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["days"]
    assert all(isinstance(value, float) for value, _, _ in days.values())
    await setup.restart()
    await setup.poll(local(TODAY + timedelta(days=1), 15))
    assert "cannot be read" not in caplog.text
    assert setup.state("gas_cost_previous_day").state == "7.0"
    assert all(math.isfinite(row["sum"]) for row in await rows(setup.hass, TOTAL))


async def test_a_diary_saved_with_a_bad_day_is_read(setup, hass_storage, caplog) -> None:  # noqa: F811
    """Home Assistant stores NaN and Infinity as null."""
    await setup.start(tariff("2025-01-01"))
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    heating = hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]
    heating["days"]["2025-12-07"][0] = None
    heating["running_day"][1] = None
    await setup.restart()
    await setup.poll(local(TODAY + timedelta(days=1), 15))
    assert "cannot be read" not in caplog.text
    assert setup.state("gas_cost_previous_day").state == "7.0"
    assert setup.state("gas_cost_previous_month").state == "180.0"
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    days = hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["days"]
    assert days["2025-12-07"][0] == 5.0  # from the list again


async def test_infinite_costs_in_the_recorder_are_not_taken_over(setup, hass_storage) -> None:  # noqa: F811
    """What an earlier version worked out from such a day must not come back into the diary."""
    metadata = StatisticMetaData(
        mean_type=StatisticMeanType.NONE, has_sum=True, name="cost", source=DOMAIN, statistic_id=TOTAL,
        unit_class=None, unit_of_measurement="EUR",
    )
    known = {date(2024, 1, 1): (7.0, 7.0), date(2024, 1, 2): (math.inf, math.inf), date(2024, 1, 3): (7.0, math.inf)}
    async_add_external_statistics(
        setup.hass,
        metadata,
        [StatisticData(start=local(day, 0), state=state, sum=total) for day, (state, total) in known.items()],
    )
    await setup.start(tariff("2025-01-01"))
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    assert hass_storage[DIARY]["data"]["devices"][IDENT]["kept"] == {
        "total": {"2024-01-01": 7.0, "2024-01-03": 7.0}
    }
    assert (await rows(setup.hass, TOTAL))[-1]["sum"] < 10_000


@pytest.mark.parametrize("daily", [False, True])
async def test_infinite_gas_in_the_recorder_is_not_taken_over(setup, hass_storage, daily) -> None:  # noqa: F811
    """Also with our daily statistic on, which keeps the days the diary does not know."""
    sid = f"vicare_extras:{IDENT}_gas_heating"
    add_gas_statistic(setup.hass, sid, {date(2025, 2, 1): 4.0, date(2025, 2, 2): math.inf, date(2025, 2, 3): 5.0})
    # Before the first day of the diary
    add_gas_statistic(setup.hass, f"vicare_extras:{IDENT}_gas_total", {date(2023, 1, 1): 4.0, date(2023, 1, 2): math.inf})
    await setup.start(tariff("2025-01-01"), options={CONF_IMPORT_GAS: daily})
    assert await setup.hass.config_entries.async_unload(setup.entry.entry_id)
    days = hass_storage[DIARY]["data"]["devices"][IDENT]["circuits"]["heating"]["days"]
    assert {day: value for day, (value, _, _) in days.items() if day < "2025-03"} == {"2025-02-01": 4.0, "2025-02-03": 5.0}
    if daily:
        for circuit in ("heating", "total"):
            stored = await rows(setup.hass, f"vicare_extras:{IDENT}_gas_{circuit}")
            assert stored and all(math.isfinite(row["state"]) and math.isfinite(row["sum"]) for row in stored)
