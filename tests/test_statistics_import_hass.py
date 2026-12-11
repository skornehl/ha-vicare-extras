"""Daily electricity statistics written to the recorder (needs the test harness)."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging

import pytest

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
from custom_components.vicare_extras.power_check import (
    FROZEN,
    IMPLAUSIBLE,
    INCONSISTENT,
    OK,
    UNVERIFIED,
    ArrayCheck,
)
from custom_components.vicare_extras.statistics_import import ElectricityStatistics, statistic_id

from .common import feature

DAYS = [0.4, 8.4, 10.5, 13.8, 10.5, 13.2, 18.6, 18.6]


def _power(circuit: str, values: list[float], ts: str, **extra) -> dict:
    return feature(
        f"heating.power.consumption.{circuit}",
        {"day": {"type": "array", "value": values, "unit": "kilowattHour"}},
        timestamp=ts,
        **extra,
    )


def _device(*features: dict, status: str = OK) -> dict[str, ExtrasDevice]:
    """One device; the coordinator's array check gave every day array `status`."""
    ts = dt_util.parse_datetime(features[0]["timestamp"])
    fetched = dt_util.as_local(ts) + timedelta(minutes=5)
    dev = ExtrasDevice("gw_dev", "E3 Vitocal 17", {f["feature"]: f for f in features}, fetched)
    dev.array_status = {(f["feature"], "day"): status for f in features}
    return {"gw_dev": dev}


# Before every fixture date, so the rows stay in the query whenever the tests run.
QUERY_START = datetime(2026, 1, 1, tzinfo=dt_util.UTC)


async def _rows(hass, sid: str) -> list[dict]:
    start = QUERY_START
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, None, {sid}, "hour", None, {"state", "sum"}
    )
    return result.get(sid, [])


async def _run(hass, stats: ElectricityStatistics, devices) -> None:
    await stats.async_update(devices)
    await async_wait_recording_done(hass)


async def test_window_is_written_rewritten_and_continued(recorder_mock, hass) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    sid = statistic_id("gw_dev", "heating")
    stats = ElectricityStatistics(hass)

    await _run(hass, stats, _device(_power("heating", DAYS, "2026-12-04T11:10:21Z")))
    rows = await _rows(hass, sid)
    assert len(rows) == 7
    assert rows[-1]["state"] == 8.4
    assert rows[-1]["sum"] == round(sum(DAYS[1:]), 3)

    # Same data again, also from a fresh instance (as after a restart): no duplicates
    await _run(hass, stats, _device(_power("heating", DAYS, "2026-12-04T12:00:00Z")))
    await _run(hass, ElectricityStatistics(hass), _device(_power("heating", DAYS, "2026-12-04T12:00:00Z")))
    assert len(await _rows(hass, sid)) == 7

    # Next day: 03.12. corrected 8.4 -> 9.0, 04.12. new; sums stay continuous
    later = [2.0, 9.9, 9.0, *DAYS[2:7]]
    await _run(hass, stats, _device(_power("heating", later, "2026-12-05T11:00:00Z")))
    rows = await _rows(hass, sid)
    assert len(rows) == 8
    assert [r["state"] for r in rows[-2:]] == [9.0, 9.9]
    assert rows[-1]["sum"] == round(sum(DAYS[1:]) - 8.4 + 9.0 + 9.9, 3)
    assert rows[0]["sum"] == 18.6  # 27.11. left the window and stays as it was

    ids = await get_instance(hass).async_add_executor_job(list_statistic_ids, hass, {sid})
    assert ids[0]["source"] == "vicare_extras"
    assert ids[0]["statistics_unit_of_measurement"] == "kWh"


async def test_circuits_disabled_features_and_stale_timestamps(recorder_mock, hass) -> None:
    ts = "2026-12-04T11:10:21Z"
    devices = _device(
        _power("heating", DAYS, ts),
        _power("dhw", DAYS, ts, isEnabled=False),
        _power("total", DAYS, "2026-12-02T11:00:00Z"),  # timestamp two days before the fetch
    )
    await _run(hass, ElectricityStatistics(hass), devices)
    assert len(await _rows(hass, statistic_id("gw_dev", "heating"))) == 7
    assert await _rows(hass, statistic_id("gw_dev", "dhw")) == []
    assert await _rows(hass, statistic_id("gw_dev", "total")) == []


async def test_devices_without_arrays_write_nothing(recorder_mock, hass) -> None:
    gas = feature("heating.gas.consumption.summary.heating", {})
    devices = {"gw_dev": ExtrasDevice("gw_dev", "E3 Vitodens 200", {gas["feature"]: gas}, datetime.now())}
    await _run(hass, ElectricityStatistics(hass), devices)
    assert await _rows(hass, statistic_id("gw_dev", "heating")) == []


async def test_busy_run_is_skipped(recorder_mock, hass) -> None:
    stats = ElectricityStatistics(hass)
    stats._busy = True
    await _run(hass, stats, _device(_power("heating", DAYS, "2026-12-04T11:10:21Z")))
    assert await _rows(hass, statistic_id("gw_dev", "heating")) == []
    assert stats._pending is not None  # kept for the pass after the running one


async def test_update_during_a_pass_runs_once_afterwards(recorder_mock, hass, monkeypatch) -> None:
    # Review on PR #30: a snapshot arriving while a pass waits for the
    # recorder must not be lost, and must not start a second writer.
    stats = ElectricityStatistics(hass)
    first = _device(_power("heating", DAYS, "2026-12-04T11:10:21Z"))
    second = _device(_power("heating", DAYS, "2026-12-05T11:10:21Z"))
    third = _device(_power("heating", DAYS, "2026-12-06T11:10:21Z"))
    seen: list[dict] = []

    async def fake_pass(devices):
        seen.append(devices)
        if len(seen) == 1:
            await stats.async_update(second)  # skipped, kept
            await stats.async_update(third)  # replaces the kept one
            assert stats._busy

    monkeypatch.setattr(stats, "_async_pass", fake_pass)
    await stats.async_update(first)
    assert seen == [first, third]
    assert not stats._busy and stats._pending is None


async def test_errors_are_logged_once_per_streak(recorder_mock, hass, caplog, monkeypatch) -> None:
    stats = ElectricityStatistics(hass)

    async def boom(sid):
        raise RuntimeError("db gone")

    monkeypatch.setattr(stats, "_async_stored", boom)
    devices = _device(_power("heating", DAYS, "2026-12-04T11:10:21Z"))
    with caplog.at_level(logging.DEBUG, logger="custom_components.vicare_extras.statistics_import"):
        await stats.async_update(devices)
        await stats.async_update(devices)
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert not stats._busy


async def test_without_recorder_warns_once(hass, caplog) -> None:
    stats = ElectricityStatistics(hass)
    devices = _device(_power("heating", DAYS, "2026-12-04T11:10:21Z"))
    await stats.async_update(devices)
    await stats.async_update(devices)
    warnings = [r for r in caplog.records if "recorder is not running" in r.getMessage()]
    assert len(warnings) == 1


async def test_missing_day_keeps_its_stored_value(recorder_mock, hass) -> None:
    sid = statistic_id("gw_dev", "heating")
    stats = ElectricityStatistics(hass)
    await _run(hass, stats, _device(_power("heating", DAYS, "2026-12-04T11:10:21Z")))
    gap = list(DAYS)
    gap[2] = None  # 02.12. missing in a later fetch
    await _run(hass, stats, _device(_power("heating", gap, "2026-12-04T12:00:00Z")))
    rows = await _rows(hass, sid)
    sums = [r["sum"] for r in rows]
    assert all(b > a for a, b in zip(sums, sums[1:]))
    assert rows[-1]["sum"] == round(sum(DAYS[1:]), 3)


async def test_unchanged_window_is_written_again_after_the_retry_time(recorder_mock, hass, monkeypatch) -> None:
    import custom_components.vicare_extras.statistics_import as mod

    calls = []
    real = mod.async_add_external_statistics
    monkeypatch.setattr(mod, "async_add_external_statistics", lambda *a: (calls.append(1), real(*a)))
    clock = [1000.0]
    monkeypatch.setattr(mod, "time_monotonic", lambda: clock[0])
    stats = ElectricityStatistics(hass)
    devices = _device(_power("heating", DAYS, "2026-12-04T11:10:21Z"))
    await _run(hass, stats, devices)
    await _run(hass, stats, devices)
    assert len(calls) == 1
    clock[0] += mod.RETRY_SECONDS + 1
    await _run(hass, stats, devices)
    assert len(calls) == 2
    assert len(await _rows(hass, statistic_id("gw_dev", "heating"))) == 7


async def test_missing_newest_day_is_rewritten_with_a_correction(recorder_mock, hass) -> None:
    sid = statistic_id("gw_dev", "heating")
    stats = ElectricityStatistics(hass)
    await _run(hass, stats, _device(_power("heating", DAYS, "2026-12-04T11:10:21Z")))
    later = list(DAYS)
    later[1] = None  # 03.12. missing
    later[2] = 11.5  # 02.12. corrected from 10.5
    await _run(hass, stats, _device(_power("heating", later, "2026-12-04T12:00:00Z")))
    rows = await _rows(hass, sid)
    assert rows[-1]["state"] == 8.4
    assert rows[-1]["sum"] == round(sum(DAYS[1:]) + 1.0, 3)
    assert rows[-1]["sum"] - rows[-2]["sum"] == pytest.approx(8.4)


@pytest.mark.parametrize("status", [FROZEN, INCONSISTENT, UNVERIFIED, None])
async def test_untrusted_arrays_are_not_written(recorder_mock, hass, status) -> None:
    """Issue #28: a frozen array would put 3 Dec's 11.1 kWh on 7 Dec."""
    devices = _device(_power("total", [0.4, 11.1, 15.2, 17.2, 16, 16.1, 23, 26], "2026-12-08T09:00:00Z"))
    if status is None:
        devices["gw_dev"].array_status = {}
    else:
        devices["gw_dev"].array_status = {("heating.power.consumption.total", "day"): status}
    await _run(hass, ElectricityStatistics(hass), devices)
    assert await _rows(hass, statistic_id("gw_dev", "total")) == []


async def test_stored_days_stay_while_the_array_is_frozen(recorder_mock, hass) -> None:
    """Days written from a current array are not overwritten by the frozen one."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    sid = statistic_id("gw_dev", "total")
    stats = ElectricityStatistics(hass)
    days = [0.4, 11.1, 15.2, 17.2, 16, 16.1, 23, 26]
    await _run(hass, stats, _device(_power("total", days, "2026-12-04T11:10:21Z")))
    before = await _rows(hass, sid)
    assert before[-1]["state"] == 11.1  # 3 Dec
    # 8 Dec, same array, timestamp current: the coordinator calls it frozen
    await _run(hass, stats, _device(_power("total", days, "2026-12-08T09:00:00Z"), status=FROZEN))
    assert await _rows(hass, sid) == before


async def test_closed_days_are_imported_while_today_is_implausible(recorder_mock, hass) -> None:
    """Today's total is below heating + hot water; the closed days are still written."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    check = ArrayCheck()
    yesterday, today = "2026-03-09T20:00:00Z", "2026-03-10T11:00:00Z"
    closed = {"heating": [8.0, 9.0, 7.5], "dhw": [2.0, 2.5, 1.5], "total": [10.0, 11.5, 9.0]}
    oldest = {"heating": 6.0, "dhw": 2.0, "total": 8.0}
    # Yesterday: today's closed days one place further on.
    check.update(
        "gw_dev",
        {f["feature"]: f for f in (_power(c, [*v, oldest[c]], yesterday) for c, v in closed.items())},
    )
    today_values = {"heating": 1.0, "dhw": 1.5, "total": 1.0}  # total without hot water
    features = [_power(c, [today_values[c], *v], today) for c, v in closed.items()]
    devices = _device(*features)
    devices["gw_dev"].array_status = check.update("gw_dev", {f["feature"]: f for f in features})
    assert devices["gw_dev"].array_status[("heating.power.consumption.total", "day[0]")] == IMPLAUSIBLE
    await _run(hass, ElectricityStatistics(hass), devices)
    for circuit, values in closed.items():
        rows = await _rows(hass, statistic_id("gw_dev", circuit))
        assert [r["state"] for r in rows] == values[::-1]
