"""When electricity days count as sure: the findings of the review of the electricity costs.

Viessmann's electricity lists stop for days now and then (issue #28). These
tests drive a heat pump through such cases and check which days are sure and
which are only estimates. The numbers are invented: a heat pump that uses
10 to 14 kWh a day for heating and 2 to 4 for hot water.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
import json
from typing import Any

import pytest

from homeassistant.util import dt as dt_util

from custom_components.vicare_extras.costs import CORE_SUMMARY, Measured, Quantity, merge_month
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics
from custom_components.vicare_extras.diary import Circuit

from .common import feature, num
from .gas_setup import IDENT, House, add_core_sensor, consumption, local, settle
from .test_electricity_costs_hass import PREFIX, HeatPump, tariff
from .test_gas_tracker_hass import _quiet_database  # noqa: F401 - fixture

ALL = ("heating", "dhw", "total")
SUMMARY_KEYS = {
    "heating": "energy_summary_consumption_heating_currentday",
    "dhw": "energy_dhw_summary_consumption_heating_currentday",
    "total": "power consumption today",
}


def _irregular(day: date) -> tuple[float, float]:
    """No short period: a list some days off never looks right, a list in place always does."""
    o = day.toordinal()
    return round(10 + (o * 7919 % 47) / 10, 1), round(2 + (o * 104729 % 23) / 10, 1)


def _vary(day: date) -> tuple[float, float]:
    """Every day a little different: a list two days off cannot look right."""
    o = day.toordinal()
    return float(10 + o % 5), float(2 + o % 3)


def _summer(day: date) -> tuple[float, float]:
    """No heating from May on, hot water every day."""
    return (0.0 if day >= date(2025, 5, 1) else 12.0), float(2 + day.toordinal() % 3)


class Lists(HeatPump):
    """A heat pump whose lists stop, and whose month list may keep a stale value."""

    def __init__(self, hass, freezer, house: House) -> None:
        super().__init__(hass, freezer, house)
        # circuit -> month label -> what the month list shows for it once closed
        self.months: dict[str, dict[str, float]] = {}
        self.change: Callable[[list[dict[str, Any]], datetime], list[dict[str, Any]]] | None = None

    def features(self, now: datetime) -> list[dict[str, Any]]:
        out = super().features(now)
        today = dt_util.as_local(now).date()
        for item in out:
            circuit = item["feature"].removeprefix(PREFIX)
            if circuit not in self.months or "month" not in item["properties"]:
                continue
            values = list(item["properties"]["month"]["value"])
            for label, value in self.months[circuit].items():
                index = (today.year * 12 + today.month) - (int(label[:4]) * 12 + int(label[5:]))
                if 1 <= index < len(values):
                    values[index] = value
            item["properties"] = {**item["properties"], "month": {**item["properties"]["month"], "value": values}}
        return self.change(out, now) if self.change else out

    def quantities(self, circuit: str) -> dict[date, Any]:
        return self.entry.runtime_data.costs["electricity"]._quantities[IDENT][circuit]

    def diary_device(self):
        return self.entry.runtime_data.costs["electricity"].diary.devices[IDENT]

    async def days(self, first: date, last: date, hours: tuple[int, ...] = (1, 13, 21)) -> None:
        day = first
        while day <= last:
            for hour in hours:
                await self.poll(local(day, hour))
            day += timedelta(days=1)


async def _diagnosed(setup: Lists) -> dict[str, Any]:
    """The diagnostics of the electricity costs."""
    return (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"][0]["electricity_costs"]


def _house(gas: Callable[[date], tuple[float, float]] = _vary, circuits: tuple[str, ...] = ALL) -> House:
    return House(gas, circuits=circuits, prefix=PREFIX)


@pytest.fixture
async def heat_pump(recorder_mock, extras_hass, hass_storage, freezer):
    await extras_hass.config.async_set_time_zone("Europe/Berlin")
    extras_hass.config.currency = "EUR"
    freezer.move_to(local(date(2025, 11, 20)))
    return lambda house=None: Lists(extras_hass, freezer, house or _house())


def _core_rows(seen: dict[date, float]) -> dict[datetime, tuple[float, float]]:
    """Hourly (state, sum) of a core "today" sensor that had `seen[day]` at midnight."""
    out, total = {}, 0.0
    for day in sorted(seen):
        begin, end = dt_util.as_utc(local(day, 0)), dt_util.as_utc(local(day + timedelta(days=1), 0))
        hours = round((end - begin).total_seconds() / 3600)
        for hour in range(hours):
            state = seen[day] * (hour + 1) / hours
            out[begin + timedelta(hours=hour)] = (round(state, 4), round(total + state, 4))
        total += seen[day]
    return out


async def test_a_summer_month_of_zeros_makes_its_days_sure(heat_pump) -> None:
    """Finding 1: the heating list is all zeros and never moves, but June closed with 0."""
    setup = heat_pump(_house(_summer))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 6, 20))
    await setup.days(date(2025, 6, 21), date(2025, 7, 3), (1, 13))
    june = {day: q for day, q in setup.quantities("heating").items() if (day.year, day.month) == (2025, 6)}
    assert len(june) == 30
    assert {q.value for q in june.values()} == {0.0}
    assert not [day for day, q in june.items() if q.estimated]


def _never(day: date) -> tuple[float, float]:
    """A heat pump that never heats: its heating lists have shown 0 all along."""
    return 0.0, float(2 + day.toordinal() % 3)


async def test_a_list_of_zeros_all_along_makes_its_days_sure(heat_pump) -> None:
    """Finding 1 again: such a list is never seen moving on, but it only says that nothing was used."""
    setup = heat_pump(_house(_never))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 6, 20))
    await setup.days(date(2025, 6, 21), date(2025, 7, 3), (1, 13))
    june = {day: q for day, q in setup.quantities("heating").items() if (day.year, day.month) == (2025, 6)}
    assert len(june) == 30
    assert {q.value for q in june.values()} == {0.0}
    assert not [day for day, q in june.items() if q.estimated]
    # Only the month that was out of the list before its total was seen running stays unsure.
    assert setup.diary_device().circuits["heating"].unsure <= {"2024-06"}


async def test_a_stale_month_confirms_no_days(heat_pump) -> None:
    """Finding 2: the lists stop on 26 Nov at noon until 8 Dec, the core said 0 meanwhile, and
    November closes at the value it had when the lists stopped. Every day of November is
    known, so once it is read the stale month seems to confirm the zeros."""
    setup = heat_pump()
    stop = local(date(2025, 11, 26), 12, 30)
    frozen = setup.house.features(stop, setup.unit)
    stale = {c: next(f for f in frozen if f["feature"] == PREFIX + c)["properties"]["month"]["value"][0] for c in ALL}
    for c, key in SUMMARY_KEYS.items():
        index = ALL.index(c)
        values = {}
        day = date(2025, 10, 20)
        while day <= date(2025, 12, 31):
            if date(2025, 11, 27) <= day <= date(2025, 12, 8):
                values[day] = 0.0
            elif day == date(2025, 11, 26):
                # As much as the list had at noon.
                values[day] = round(setup.house.used(day)[index] * 0.1, 3)
            else:
                values[day] = setup.house.used(day)[index]
            day += timedelta(days=1)
        add_core_sensor(setup.hass, setup.vicare, key, _core_rows(values), "kWh")
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 2))
    await setup.days(date(2025, 11, 3), date(2025, 11, 25), (1, 13))
    setup.stopped = {c: stop for c in ALL}
    setup.summaries = {"heating": 0.0, "dhw": 0.0}
    await setup.days(date(2025, 11, 26), date(2025, 12, 8), (1, 13))
    setup.stopped, setup.summaries = {}, {}
    setup.months = {c: {"2025-11": stale[c]} for c in ALL}
    await setup.days(date(2025, 12, 9), date(2025, 12, 10), (1, 13))
    # Until New Year, November does not add up with the year; from then on nothing guards it.
    await setup.days(date(2025, 12, 11), date(2026, 1, 3), (13,))
    heating = setup.quantities("heating")
    # Nothing confirms the zeros of the core: none of these days is sure.
    for day in (date(2025, 11, 27) + timedelta(days=i) for i in range(4)):
        assert heating[day].estimated, day
    # What the list showed while it ran stays sure.
    assert not [day for day in (date(2025, 11, 3) + timedelta(days=i) for i in range(23)) if heating[day].estimated]


async def test_a_month_of_a_list_that_was_never_seen_moving_is_no_proof(heat_pump) -> None:
    """Finding 5: set up on 3 Dec while the lists stand still since 28 Nov: what they show as
    November is October, 372 kWh. The core's 360 kWh of November are close enough to be
    scaled to it; until the lists move again, nothing of it may be sure."""
    setup = heat_pump(_house(lambda day: (12.0, 3.0)))
    for c, key in SUMMARY_KEYS.items():
        rows = setup.house.counter(date(2025, 10, 25), date(2025, 12, 31), ALL.index(c))
        add_core_sensor(setup.hass, setup.vicare, key, rows, "kWh")
    stop = local(date(2025, 11, 28), 12, 30)
    setup.stopped = {c: stop for c in ALL}
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 12, 3))
    await setup.days(date(2025, 12, 4), date(2025, 12, 5))
    november = {day: q for day, q in setup.quantities("heating").items() if (day.year, day.month) == (2025, 11)}
    assert len(november) == 30
    assert [day for day, q in november.items() if not q.estimated] == []
    assert (await _diagnosed(setup))["circuits"]["heating"]["unsure_months"] > 0
    setup.stopped = {}
    await setup.days(date(2025, 12, 6), date(2025, 12, 7))
    november = {day: q for day, q in setup.quantities("heating").items() if (day.year, day.month) == (2025, 11)}
    assert sum(q.value for q in november.values()) == pytest.approx(360.0, abs=0.01)
    assert not [day for day, q in november.items() if q.estimated]
    assert (await _diagnosed(setup))["circuits"]["heating"]["unsure_months"] == 0


async def test_listed_zeros_after_a_stop_do_not_beat_the_month(heat_pump) -> None:
    """Finding 6: after a stop all lists show 0 for three days of November; the closed month is right.

    Every day of November is in the lists, so nothing else can take up what is missing.
    """
    setup = heat_pump()
    lost = {date(2025, 11, 22), date(2025, 11, 23), date(2025, 11, 24)}

    def zeros(out: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
        today = dt_util.as_local(now).date()
        for item in out:
            if "day" not in item["properties"]:
                continue
            values = list(item["properties"]["day"]["value"])
            for index in range(1, len(values)):
                if today - timedelta(days=index) in lost:
                    values[index] = 0.0
            item["properties"] = {**item["properties"], "day": {**item["properties"]["day"], "value": values}}
        return out

    setup.change = zeros
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 8))
    await setup.days(date(2025, 11, 9), date(2025, 12, 2), (1, 13))
    heating = setup.quantities("heating")
    november = [q.value for day, q in heating.items() if (day.year, day.month) == (2025, 11)]
    truth = sum(setup.house.used(date(2025, 11, d))[0] for d in range(1, 31))
    assert sum(november) == pytest.approx(truth, abs=0.01)
    assert all(heating[day].estimated for day in lost)


async def test_one_poll_without_the_heating_list_does_not_switch_to_the_total_for_good(heat_pump) -> None:
    """Finding 3: only cooling stays; a list that was missing once does not."""
    setup = heat_pump()
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 25))
    assert not setup.diary_device().uses_total
    setup.change = lambda out, now: [f for f in out if not f["feature"].endswith("heating")]
    await setup.poll(local(date(2025, 11, 25), 15))
    assert setup.diary_device().uses_total
    setup.change = None
    await setup.poll(local(date(2025, 11, 25), 17))
    assert not setup.diary_device().uses_total


async def test_cooling_keeps_the_total(heat_pump) -> None:
    """Finding 3, the other way: once it cooled, the total counts also without cooling now."""
    setup = heat_pump()
    cooling = feature(f"{PREFIX}summary.cooling", {"currentDay": num(1.5, "kilowattHour")})
    setup.more = [cooling]
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 25))
    assert setup.diary_device().uses_total
    setup.more = []
    await setup.poll(local(date(2025, 11, 25), 15))
    assert setup.diary_device().uses_total
    shown = await _diagnosed(setup)
    assert (shown["uses_total"], shown["total_for_good"]) == (True, True)


async def test_a_list_two_days_behind_is_not_read(heat_pump) -> None:
    """Finding 4: Home Assistant is off from 4 Dec 20:00 to 6 Dec 13:00, the lists stop at 22:00."""
    setup = heat_pump(_house(_irregular))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 28))
    await setup.days(date(2025, 11, 29), date(2025, 12, 3))
    await setup.poll(local(date(2025, 12, 4), 13))
    await setup.poll(local(date(2025, 12, 4), 20))
    setup.stopped = {c: local(date(2025, 12, 4), 22) for c in ALL}
    await setup.poll(local(date(2025, 12, 6), 13))
    days = setup.diary_device().circuits["heating"].days
    for day in (date(2025, 12, 4), date(2025, 12, 5)):
        listed = days.get(day)
        assert listed is None or listed.source != "list", (day, listed)


async def test_a_doubtful_value_of_today_stays_doubtful_in_the_list(heat_pump) -> None:
    """Finding 7: the list stands still all day, the summary from 10:00 on; at midnight the
    list takes the stuck value of the summary as the day. Without a total list nothing
    else gives it away."""
    setup = heat_pump(_house(circuits=("heating", "dhw")))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 25))
    await setup.days(date(2025, 11, 26), date(2025, 11, 27))
    day = date(2025, 11, 28)
    stuck = round(setup.house.used(day)[0] * 10 / 25, 3)
    # It stopped before midnight: it is not seen moving on into the day.
    setup.stopped = {"heating": local(day - timedelta(days=1), 21, 30)}
    setup.summaries = {"heating": stuck}
    for hour in (10, 14, 18, 22):
        await setup.poll(local(day, hour))
    assert (await _diagnosed(setup))["circuits"]["heating"]["today_doubtful"]

    def listed(out: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
        index = (dt_util.as_local(now).date() - day).days
        for item in out:
            if item["feature"] == PREFIX + "heating":
                values = list(item["properties"]["day"]["value"])
                values[index] = stuck
                item["properties"] = {**item["properties"], "day": {**item["properties"]["day"], "value": values}}
        return out

    setup.stopped, setup.summaries, setup.change = {}, {}, listed
    await setup.days(date(2025, 11, 29), date(2025, 11, 30), (1, 13))
    assert setup.quantities("heating")[day].estimated
    assert (await _diagnosed(setup))["circuits"]["heating"]["doubted_days"] == 1
    # Viessmann puts the right value into the list later: that one is sure.
    setup.change = None
    await setup.days(date(2025, 12, 1), date(2025, 12, 1), (1, 13))
    assert not setup.quantities("heating")[day].estimated
    assert setup.quantities("heating")[day].value == pytest.approx(setup.house.used(day)[0])
    assert (await _diagnosed(setup))["circuits"]["heating"]["doubted_days"] == 0


async def test_a_device_with_hot_water_only(heat_pump) -> None:
    """Finding 9: no heating at all is not a missing heating."""
    setup = heat_pump(_house(circuits=("dhw",)))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 25))
    await setup.days(date(2025, 11, 26), date(2025, 11, 28))
    attrs = setup.state("electricity_cost_previous_day").attributes
    assert attrs["missing_days"] == 0
    assert attrs["energy_kwh"] == setup.house.used(date(2025, 11, 27))[1]
    await settle(setup.hass)


# ---------------------------------------------------- second review, both ways


def _right_or_estimated(setup: Lists, first: date, last: date) -> dict[date, tuple[float, float]]:
    """Days that are shown as sure, but are not what was used."""
    quantities = setup.quantities("heating")
    out = {}
    day = first
    while day <= last:
        shown, used = quantities[day], setup.house.used(day)[0]
        if not shown.estimated and abs(shown.value - used) > 1e-6:
            out[day] = (shown.value, used)
        day += timedelta(days=1)
    return out


async def test_a_list_read_after_days_off_is_checked_when_it_moves_on(heat_pump) -> None:
    """Home Assistant is off from 1 Dec 13:00 to 12 Dec 13:00, the lists stop on 3 Dec at 22:00.
    That the list moved on since says nothing; nothing stored is left to compare it with."""
    setup = heat_pump(_house(_irregular))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 22))
    await setup.days(date(2025, 11, 23), date(2025, 12, 1), (1, 13))
    setup.stopped = {c: local(date(2025, 12, 3), 22) for c in ALL}
    await setup.poll(local(date(2025, 12, 12), 13))
    await setup.poll(local(date(2025, 12, 13), 13))
    setup.stopped = {}
    await setup.days(date(2025, 12, 14), date(2026, 1, 3), (1, 13))
    assert _right_or_estimated(setup, date(2025, 12, 1), date(2025, 12, 31)) == {}
    assert [day.day for day in (date(2025, 12, 5), date(2025, 12, 6)) if setup.quantities("heating")[day].estimated] == [5, 6]


async def test_days_off_with_lists_that_run_on(heat_pump) -> None:
    """The other way: the lists ran on. Once they move on, all they showed is sure, also the
    oldest day, which is out of the list by then."""
    setup = heat_pump(_house(_irregular))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 22))
    await setup.days(date(2025, 11, 23), date(2025, 12, 1), (1, 13))
    await setup.poll(local(date(2025, 12, 12), 13))
    assert setup.quantities("heating")[date(2025, 12, 11)].estimated
    await setup.poll(local(date(2025, 12, 13), 13))
    quantities = setup.quantities("heating")
    # The list of 12 Dec reached back to 5 Dec.
    assert [day.day for day in quantities if date(2025, 12, 5) <= day <= date(2025, 12, 12) and quantities[day].estimated] == []
    assert _right_or_estimated(setup, date(2025, 12, 5), date(2025, 12, 12)) == {}


async def test_a_summary_that_goes_on_while_the_list_stands_still(heat_pump) -> None:
    """The lists stop on 28 Nov at 10:00 and are still running ones that day; the summary goes
    on. After midnight the list shows the stuck value as the day."""
    setup = heat_pump(_house(_irregular))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 20))
    await setup.days(date(2025, 11, 21), date(2025, 11, 27), (1, 13))
    day = date(2025, 11, 28)
    await setup.poll(local(day, 1))
    stop = local(day, 10)
    setup.stopped = {c: stop for c in ALL}
    for hour in (11, 14, 18, 22):
        await setup.poll(local(day, hour))
    assert setup.diary_device().circuits["heating"].doubtful
    setup.stopped, setup.change = {}, _stuck_in_the_list(setup, day, stop)
    await setup.days(date(2025, 11, 29), date(2025, 12, 2), (1, 13))
    assert setup.quantities("heating")[day].estimated


async def test_use_only_in_the_morning_is_sure(heat_pump) -> None:
    """The other way: nothing used after 10:00, list and summary stand still together. A stop
    of everything at once looks just the same, and stays unseen."""
    setup = heat_pump(_house(_irregular))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 20))
    await setup.days(date(2025, 11, 21), date(2025, 11, 27), (1, 13))
    day = date(2025, 11, 28)
    await setup.poll(local(day, 1))
    stop = local(day, 10)
    morning = {c: next(f for f in setup.house.features(stop, setup.unit) if f["feature"] == PREFIX + c)["properties"]["day"]["value"][0] for c in ALL}
    setup.stopped = {c: stop for c in ALL}
    setup.summaries = {"heating": morning["heating"], "dhw": morning["dhw"]}
    for hour in (11, 14, 18, 22):
        await setup.poll(local(day, hour))
    assert not setup.diary_device().circuits["heating"].doubtful
    setup.stopped, setup.summaries, setup.change = {}, {}, _stuck_in_the_list(setup, day, stop)
    await setup.days(date(2025, 11, 29), date(2025, 12, 2), (1, 13))
    assert not setup.quantities("heating")[day].estimated
    assert setup.quantities("heating")[day].value == morning["heating"]


def _stuck_in_the_list(setup: Lists, day: date, stop: datetime) -> Callable[[list[dict[str, Any]], datetime], list[dict[str, Any]]]:
    """The lists show for `day` what they had at `stop`."""
    stuck = {c: next(f for f in setup.house.features(stop, setup.unit) if f["feature"] == PREFIX + c)["properties"]["day"]["value"][0] for c in ALL}

    def listed(out: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
        index = (dt_util.as_local(now).date() - day).days
        for item in out:
            circuit = item["feature"].removeprefix(PREFIX)
            if circuit in stuck and "day" in item["properties"]:
                values = list(item["properties"]["day"]["value"])
                values[index] = stuck[circuit]
                item["properties"] = {**item["properties"], "day": {**item["properties"]["day"], "value": values}}
        return out

    return listed


async def test_a_list_of_zeros_without_a_witness(heat_pump) -> None:
    """Built in June, heating and hot water lists but no total. The heating list of zeros stops
    on 28 Sep, heating starts on 1 Oct: a 0 cannot vouch for itself."""
    house = House(lambda day: (12.0 if day >= date(2025, 10, 1) else 0.0, 3.0), built=date(2025, 6, 1), circuits=("heating", "dhw"), prefix=PREFIX)
    setup = heat_pump(house)
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 9, 20))
    await setup.days(date(2025, 9, 21), date(2025, 9, 27), (1, 13))
    setup.stopped = {"heating": local(date(2025, 9, 28), 12)}
    await setup.days(date(2025, 9, 28), date(2025, 10, 5), (1, 13))
    assert _right_or_estimated(setup, date(2025, 10, 1), date(2025, 10, 4)) == {}
    # The same zeros of September, with nothing to vouch for them, are estimates.
    assert setup.quantities("heating")[date(2025, 9, 25)].estimated


async def test_heating_that_ends_in_may(heat_pump) -> None:
    """Heating stops after 10 May. The total list vouches for the zeros, and May is right."""
    setup = heat_pump(_house(lambda day: (12.0 if day <= date(2025, 5, 10) else 0.0, float(2 + day.toordinal() % 3))))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 4, 25))
    await setup.days(date(2025, 4, 26), date(2025, 6, 5), (1, 13))
    heating = setup.diary_device().circuits["heating"]
    assert heating.months["2025-05"] == 120.0 and "2025-05" not in heating.running_months
    may = {day: q for day, q in setup.quantities("heating").items() if (day.year, day.month) == (2025, 5)}
    assert [day for day, q in may.items() if q.estimated] == []


async def test_heating_that_ends_in_may_without_a_total(heat_pump) -> None:
    """The other way: nothing vouches for the zeros once the heating list shows only 0. Those
    days are estimates, and nothing is kept for good."""
    house = _house(lambda day: (12.0 if day <= date(2025, 5, 10) else 0.0, float(2 + day.toordinal() % 3)), ("heating", "dhw"))
    setup = heat_pump(house)
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 4, 25))
    await setup.days(date(2025, 4, 26), date(2025, 6, 5), (1, 13))
    may = {day: q for day, q in setup.quantities("heating").items() if (day.year, day.month) == (2025, 5)}
    assert not [day for day, q in may.items() if q.estimated and day <= date(2025, 5, 17)]
    assert [day for day, q in may.items() if q.estimated] == [date(2025, 5, d) for d in range(18, 32)]
    assert _right_or_estimated(setup, date(2025, 5, 1), date(2025, 5, 31)) == {}
    await setup.days(date(2026, 6, 6), date(2026, 6, 6), (13,))
    assert "2025-05" not in setup.diary_device().circuits["heating"].running_months


@pytest.mark.parametrize("restart", [False, True])
async def test_a_read_after_days_off_that_the_next_one_contradicts(heat_pump, restart) -> None:
    """Off 1-12 Dec, the lists stopped on 3 Dec at 22:00 and run again from 13 Dec: the read of
    12 Dec was 9 days behind. The next one shows other values: what only the first showed stays
    an estimate. Also after a restart in between."""
    setup = heat_pump(_house(_irregular))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 22))
    await setup.days(date(2025, 11, 23), date(2025, 12, 1), (1, 13))
    setup.stopped = {c: local(date(2025, 12, 3), 22) for c in ALL}
    await setup.poll(local(date(2025, 12, 12), 13))
    # Today from that list is no surer than its days.
    assert setup.quantities("heating")[date(2025, 12, 12)].estimated
    assert (await _diagnosed(setup))["circuits"]["heating"]["today_doubtful"]
    setup.stopped = {}
    if restart:
        await setup.crash()
        setup.report(local(date(2025, 12, 13), 1))
        await setup.restart()
    await setup.days(date(2025, 12, 13), date(2026, 1, 3), (1, 13))
    assert _right_or_estimated(setup, date(2025, 12, 1), date(2025, 12, 31)) == {}
    assert setup.quantities("heating")[date(2025, 12, 5)].estimated


async def test_summer_zeros_of_a_heat_pump_that_cools(heat_pump) -> None:
    """The total has cooling in it, from a list of its own: it still vouches for the zeros."""
    house = House(
        lambda day: (0.0 if day >= date(2025, 5, 1) else 12.0, float(2 + day.toordinal() % 3)),
        circuits=ALL, extra=2.0, prefix=PREFIX,
    )
    setup = heat_pump(house)

    def cooling(out: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
        today = dt_util.as_local(now).date()
        hour = dt_util.as_local(now).hour
        share = 0.1 if hour == 12 else hour / 25  # as House has it
        days = [round(2 * share, 3)] + [2.0] * 7
        month = [round(2.0 * (today.day - 1 + share), 3)] + [60.0] * 12
        return [*out, consumption(f"{PREFIX}cooling", now, days, month, [300.0, 300.0], "kilowattHour")]

    setup.change = cooling
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 6, 10))
    await setup.days(date(2025, 6, 11), date(2025, 6, 25), (1, 13))
    june = {day: q for day, q in setup.quantities("heating").items() if date(2025, 6, 10) <= day < date(2025, 6, 25)}
    assert len(june) == 15
    assert [day for day, q in june.items() if q.estimated] == []


def test_a_recorded_zero_gets_what_the_month_has_more() -> None:
    """The core summary said 0 on 15 Oct, a stop like issue #28; October closed right."""
    first, last = date(2025, 10, 1), date(2025, 10, 31)
    measured = {first + timedelta(days=i): Measured(12.0, CORE_SUMMARY) for i in range(31)}
    measured[date(2025, 10, 15)] = Measured(0.0, CORE_SUMMARY)
    out = merge_month(measured, first, last, 31 * 12.0, 0.1, careful=True, sure=True)
    assert out[date(2025, 10, 15)] == Quantity(12.0, True)
    assert out[date(2025, 10, 14)] == Quantity(12.0, False)
    # The other way: a month with nothing more makes the 0 sure.
    out = merge_month(measured, first, last, 30 * 12.0, 0.1, careful=True, sure=True)
    assert out[date(2025, 10, 15)] == Quantity(0.0, False)
    # Gas as before
    out = merge_month(measured, first, last, 31 * 12.0, 0.1)
    assert out[date(2025, 10, 15)] == Quantity(0.0, False)


async def test_no_doubt_about_a_circuit_the_device_does_not_have(heat_pump) -> None:
    setup = heat_pump(_house(circuits=("dhw",)))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 25))
    await setup.days(date(2025, 11, 26), date(2025, 11, 27))
    circuits = (await _diagnosed(setup))["circuits"]
    assert (circuits["heating"]["today_doubtful"], circuits["dhw"]["today_doubtful"]) == (False, False)


def test_what_is_checked_later_is_kept() -> None:
    circuit = Circuit(listed_on=date(2025, 12, 12), unchecked=date(2025, 12, 12))
    assert Circuit.load(json.loads(json.dumps(circuit.dump()))) == circuit
    assert not {"listed_on", "unchecked"} & Circuit().dump().keys()


async def test_a_list_that_comes_back_while_home_assistant_runs(heat_pump) -> None:
    """Heating and total stop on 11 Dec at 08:30, the summary goes on. On 13 Dec they move
    on, but a day behind; from 14 Dec they are right. Home Assistant runs all the time.
    The core sensor missed most of 9 Dec. A day once sure stays sure, and the recorder
    never takes the place of what the list showed."""
    setup = heat_pump(_house(_irregular))
    for circuit, key in SUMMARY_KEYS.items():
        index = ALL.index(circuit)
        seen = {}
        day = date(2025, 11, 25)
        while day <= date(2025, 12, 20):
            used = setup.house.used(day)[index]
            seen[day] = round(used * 0.4, 3) if day == date(2025, 12, 9) else used
            day += timedelta(days=1)
        add_core_sensor(setup.hass, setup.vicare, key, _core_rows(seen), "kWh")
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 12, 4))
    sure: dict[date, float] = {}

    async def poll(day: date, *times: tuple[int, int]) -> None:
        for hour, minute in times:
            await setup.poll(local(day, hour, minute))
            heating = setup.diary_device().circuits["heating"].days
            quantities = setup.quantities("heating")
            for known, value in sure.items():
                assert not quantities[known].estimated, (day, hour, known)
                assert (heating[known].source, heating[known].value) == ("list", value), (day, hour, known)
            sure.update({d: m.value for d, m in heating.items() if m.source == "list" and m.complete})

    for day in range(5, 11):
        await poll(date(2025, 12, day), (1, 0), (13, 0))
    assert date(2025, 12, 9) in sure
    stop = local(date(2025, 12, 11), 8, 30)
    setup.stopped = {"heating": stop, "total": stop}
    await poll(date(2025, 12, 11), (10, 0), (11, 0), (16, 0), (20, 50))
    await poll(date(2025, 12, 12), (8, 0), (8, 30))
    behind = local(date(2025, 12, 12), 8, 30)
    setup.stopped = {"heating": behind, "total": behind}
    await poll(date(2025, 12, 13), (8, 0), (8, 30))
    setup.stopped = {}
    for day in (14, 15, 16):
        await poll(date(2025, 12, day), (8, 0), (8, 30))
    assert _right_or_estimated(setup, date(2025, 12, 4), date(2025, 12, 15)) == {}


async def test_a_total_only_has_no_split(heat_pump) -> None:
    """The auxiliary power of a gas boiler: only a total. Its costs are not heating or hot water."""
    setup = heat_pump(_house(circuits=("total",)))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 25))
    await setup.days(date(2025, 11, 26), date(2025, 11, 27))
    for key in ("previous_day", "previous_month", "current_month", "current_year", "previous_year"):
        state = setup.state(f"electricity_cost_{key}")
        if "energy_kwh" in state.attributes:
            assert (state.attributes["heating_cost"], state.attributes["hot_water_cost"]) == (None, None), key
    assert float(setup.state("electricity_cost_previous_day").state) > 0


async def test_a_circuit_reported_later_the_same_day_works_the_costs_out_again(heat_pump) -> None:
    """Hot water only; later the same day the device reports a heating list without values."""
    setup = heat_pump(_house(circuits=("dhw",)))
    await setup.start(tariff("2025-01-01", 0.3), today=date(2025, 11, 25))
    await setup.days(date(2025, 11, 26), date(2025, 11, 27), (1, 13))
    # The same values once more, and the heating list besides
    setup.more = [feature(f"{PREFIX}heating")]
    await setup.poll(local(date(2025, 11, 27), 13))
    tracker = setup.entry.runtime_data.costs["electricity"]
    shown = {name: (p.cost, p.missing_days) for name, p in tracker.periods[IDENT].month.items()}
    tracker._basis = None  # noqa: SLF001 - worked out from scratch
    tracker._work_out(tracker.today)  # noqa: SLF001
    assert shown == {name: (p.cost, p.missing_days) for name, p in tracker.periods[IDENT].month.items()}
