"""Daily electricity statistics written to the recorder (needs the test harness)."""

from __future__ import annotations

from datetime import datetime, timedelta

from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    list_statistic_ids,
    statistics_during_period,
)
from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.coordinator import ExtrasDevice
from custom_components.vicare_extras.statistics_import import ElectricityStatistics, statistic_id

from .common import feature

DAYS = [0.4, 8.4, 10.5, 13.8, 10.5, 13.2, 18.6, 18.6]


def _device(values: list[float], ts: str) -> dict[str, ExtrasDevice]:
    power = feature(
        "heating.power.consumption.heating",
        {"day": {"type": "array", "value": values, "unit": "kilowattHour"}},
        timestamp=ts,
    )
    return {"gw_dev": ExtrasDevice("gw_dev", "E3 Vitocal 17", {power["feature"]: power}, datetime.now())}


async def _rows(hass, sid: str) -> list[dict]:
    start = dt_util.utcnow() - timedelta(days=400)
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, None, {sid}, "hour", None, {"state", "sum"}
    )
    return result.get(sid, [])


async def test_import_fills_days_once_and_continues(recorder_mock, hass) -> None:
    sid = statistic_id("gw_dev", "heating")
    stats = ElectricityStatistics(hass)

    await stats.async_update(_device(DAYS, "2026-12-04T11:10:21Z"))
    await async_wait_recording_done(hass)
    rows = await _rows(hass, sid)
    assert len(rows) == 7
    assert rows[-1]["state"] == 8.4
    assert rows[-1]["sum"] == round(sum(DAYS[1:]), 3)

    # Same data again (also with a fresh instance, as after a restart): no duplicates
    await stats.async_update(_device(DAYS, "2026-12-04T12:00:00Z"))
    await ElectricityStatistics(hass).async_update(_device(DAYS, "2026-12-04T12:00:00Z"))
    await async_wait_recording_done(hass)
    assert len(await _rows(hass, sid)) == 7

    # Next day: one new row, sum continues
    await stats.async_update(_device([1.0, 9.9, *DAYS[:6]], "2026-12-05T11:00:00Z"))
    await async_wait_recording_done(hass)
    rows = await _rows(hass, sid)
    assert len(rows) == 8
    assert rows[-1]["state"] == 9.9
    assert rows[-1]["sum"] == round(sum(DAYS[1:]) + 9.9, 3)

    ids = await get_instance(hass).async_add_executor_job(list_statistic_ids, hass, {sid})
    assert ids[0]["source"] == "vicare_extras"
    assert ids[0]["statistics_unit_of_measurement"] == "kWh"


async def test_devices_without_arrays_write_nothing(recorder_mock, hass) -> None:
    gas = feature("heating.gas.consumption.summary.heating", {})
    devices = {"gw_dev": ExtrasDevice("gw_dev", "E3 Vitodens 200", {gas["feature"]: gas}, datetime.now())}
    await ElectricityStatistics(hass).async_update(devices)
    await async_wait_recording_done(hass)
    assert await _rows(hass, statistic_id("gw_dev", "heating")) == []
