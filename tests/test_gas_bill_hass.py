"""The factor from the gas bill in the running integration (needs the test harness).

The numbers are invented. The house burns 4 m³ a day until 15 November 2025
and 6 m³ after, heating and hot water together.
"""

from __future__ import annotations

from datetime import date, timedelta
import json
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.vicare_extras.const import DOMAIN
from custom_components.vicare_extras.diagnostics import async_get_config_entry_diagnostics
from custom_components.vicare_extras.gas_costs import Measured
from custom_components.vicare_extras.gas_diary import Device

from .gas_setup import IDENT, House, add_extras_entry, changes, local, settle, tariff
from .test_gas_tracker_hass import (  # noqa: F401 - fixtures
    DIARY,
    HEATING,
    HOT_WATER,
    TODAY,
    Setup,
    _gas,
    _quiet_database,
    setup,
    writes,
)

# 12 May 2023 to 8 May 2024, 363 days; only entered months know its gas.
FIRST, LAST = date(2023, 5, 12), date(2024, 5, 8)
KWH = 16000.0


def billed(valid_from: str, price: float, kwh: float = KWH, first: date = FIRST, last: date = LAST, factor: float = 9.9):
    """A tariff with the factor from a bill; `factor` is the one it was saved with."""
    new = tariff(valid_from, price)
    bill = {"kwh": kwh, "from": first.isoformat(), "to": last.isoformat(), "factor": factor}
    new["data"] = {"valid_from": valid_from, "price": price, "bill": bill}
    return new


MONTHS = [
    {"month": f"{y}-{m:02d}", "heating": 100.0 + m, "hot_water": 30.0}
    for y, m in [*((2023, n) for n in range(5, 13)), *((2024, n) for n in range(1, 6))]
]


async def _act(setup: Setup, action: str, **data: Any) -> dict[str, Any]:
    answer = await setup.hass.services.async_call(DOMAIN, action, data, blocking=True, return_response=True)
    await settle(setup.hass)
    return answer


async def _energy(setup: Setup, prices: dict[str, float], first: date = FIRST, last: date = LAST) -> float:
    """kWh of a period, worked back from the cost of each day and its price."""
    total = 0.0
    for sid in (HEATING, HOT_WATER):
        for day, cost in (await changes(setup.hass, sid)).items():
            if first.isoformat() <= day <= last.isoformat():
                total += cost / [price for start, price in prices.items() if start <= day][-1]
    return total


def _factors(setup: Setup) -> list[float]:
    return [round(t.factor, 4) for t in setup.entry.runtime_data.gas.current_tariffs]


async def test_energy_is_that_of_the_bill(setup) -> None:
    """A billing year with two prices: both tariffs use the same bill, and its kWh come out again."""
    await setup.start(billed("2023-05-12", 0.10), billed("2024-01-01", 0.20))
    assert _factors(setup) == [9.9, 9.9]  # no gas known yet
    await _act(setup, "import_gas_months", months=MONTHS, dry_run=False)
    # 20 of 31 days of the first May, 8 of 31 of the second one
    gas = 135 * 20 / 31 + sum(130 + m for m in (6, 7, 8, 9, 10, 11, 12, 1, 2, 3, 4)) + 135 * 8 / 31
    assert _factors(setup) == [round(KWH / gas, 4)] * 2
    assert await _energy(setup, {"2023-05-12": 0.10, "2024-01-01": 0.20}) == pytest.approx(KWH, abs=0.5)


async def test_factor_follows_the_quantities(setup) -> None:
    await setup.start(billed("2023-05-12", 0.10))
    await _act(setup, "import_gas_months", months=MONTHS, dry_run=False)
    first, = _factors(setup)
    more = [{**month, "heating": month["heating"] * 1.1} for month in MONTHS]
    await _act(setup, "import_gas_months", months=more, dry_run=False)
    second, = _factors(setup)
    assert second * 1.05 < first  # more m³ for the same kWh
    assert await _energy(setup, {"2023-05-12": 0.10}) == pytest.approx(KWH, abs=0.5)


async def test_last_factor_stays_without_the_quantities(setup, hass_storage) -> None:
    """Months are taken out again, or wrong ones are entered: the costs of today keep their factor."""
    await setup.start(billed("2023-05-12", 0.10))
    await _act(setup, "import_gas_months", months=MONTHS, dry_run=False)
    last = _factors(setup)
    today = await changes(setup.hass, HEATING)
    await _act(setup, "remove_imported_gas_months", first_month="2024-02", last_month="2024-02")
    assert _factors(setup) == last
    nonsense = [{"month": "2024-02", "heating": 9000.0, "hot_water": 0.0}]
    await _act(setup, "import_gas_months", months=nonsense, dry_run=False)
    assert _factors(setup) == last  # 1.4 kWh per m³ would be no gas
    await setup.crash()
    await setup.restart()
    assert _factors(setup) == last
    assert (await changes(setup.hass, HEATING))["2025-12-09"] == today["2025-12-09"]
    # Without the diary there is still the one saved with the tariff.
    await setup.crash()
    del hass_storage[DIARY]
    await setup.restart()
    assert _factors(setup) == [9.9]


async def test_bill_of_measured_days(setup) -> None:
    """1 to 30 November 2025 from Viessmann's month, then a new day every day: the factor does not move."""
    november = (date(2025, 11, 1), date(2025, 11, 30))
    await setup.start(billed("2025-11-01", 0.10, 1650.0, *november))
    # 15 days with 4 m³ and 15 with 6 m³
    assert _factors(setup) == [11.0]
    assert await _energy(setup, {"2025-11-01": 0.10}, *november) == pytest.approx(1650, abs=0.1)
    assert setup.state("gas_cost_previous_month").attributes["energy_kwh"] == 1650.0
    for days in (1, 2):
        await setup.poll(local(TODAY + timedelta(days=days), 12 + days))
    assert _factors(setup) == [11.0]


# ------------------------------------------------------- what is really known


def _billed_2025(first: date, last: date, gas: float) -> dict[str, Any]:
    """A bill whose true factor is 10.8."""
    return billed("2025-01-01", 0.10, gas * 10.8, first, last, factor=10.8)


async def test_boiler_connected_after_the_bill_began(setup) -> None:
    """Viessmann lists the months before as 0. For a bill they are missing, they were not 0."""
    setup.house = House(_gas, built=date(2025, 2, 10))
    # What the house really burned from 1 January to 31 October: 4 m³ a day
    await setup.start(_billed_2025(date(2025, 1, 1), date(2025, 10, 31), 304 * 4.0))
    tracker = setup.entry.runtime_data.gas
    check = tracker.check_bill(tracker.tariffs[0].bill)
    # January, and February: connected on the 10th, nobody knows the days before
    assert check.missing == [date(2025, 1, 1) + timedelta(days=i) for i in range(59)]
    assert _factors(setup) == [10.8]
    # One of the two entered is not enough ...
    january, february = (
        {"month": "2025-01", "heating": 93.0, "hot_water": 31.0}, {"month": "2025-02", "heating": 84.0, "hot_water": 28.0}
    )
    await _act(setup, "import_gas_months", months=[january], dry_run=False)
    assert tracker_missing(setup) == 28
    # ... nor is only its heating: the hot water before the 10th is still unknown.
    await _act(setup, "import_gas_months", months=[{"month": "2025-02", "heating": 84.0}], dry_run=False)
    assert tracker_missing(setup) == 28
    # ... and the whole February counts, not Viessmann's part of it.
    answer = await _act(setup, "import_gas_months", months=[february], dry_run=False)
    assert answer["months"][0]["heating"]["use"] == "whole_month"
    assert tracker_missing(setup) == 0
    assert _factors(setup) == [10.8]
    assert setup.entry.runtime_data.gas.diary.factors
    assert (await changes(setup.hass, HEATING, "month"))["2025-02-01"] == pytest.approx(84 * 10.8 * 0.1, abs=1e-3)


def tracker_missing(setup: Setup) -> int:
    tracker = setup.entry.runtime_data.gas
    return len(tracker.check_bill(tracker.tariffs[0].bill).missing)


async def test_summer_without_gas_is_known(setup) -> None:
    """A 0 after the first gas is one: the boiler was there."""
    setup.house = House(lambda day: (0.0, 0.0) if day.month in (6, 7) else (3.0, 1.0))
    await setup.start(_billed_2025(date(2025, 1, 1), date(2025, 10, 31), (304 - 61) * 4.0))
    assert tracker_missing(setup) == 0
    assert _factors(setup) == [10.8]


async def test_change_of_the_boiler(recorder_mock, extras_hass, hass_storage, freezer) -> None:
    """Both were polled for some days; the old one burned nothing any more."""
    hass = extras_hass
    await hass.config.async_set_time_zone("Europe/Berlin")
    setup = Setup(hass, freezer, boilers=2)
    old = House(lambda day: (4.0, 1.0) if day < date(2025, 12, 5) else (0.0, 0.0))
    new = House(lambda day: (4.0, 1.0), built=date(2025, 12, 5))
    tariffs = [billed("2025-11-01", 0.10, 38 * 5 * 10.8, date(2025, 11, 1), date(2025, 12, 8))]
    for now in (local(TODAY - timedelta(days=1), 20), local(TODAY)):
        for number, house in enumerate((old, new)):
            setup.house = house
            setup.report(now, number)
        if setup.entry is None:
            setup.entry = add_extras_entry(hass, {}, subentries_data=tariffs)
            assert await hass.config_entries.async_setup(setup.entry.entry_id)
            await settle(hass)
        else:
            await setup.poll(now, report=False)
    tracker = setup.entry.runtime_data.gas
    check = tracker.check_bill(tracker.tariffs[0].bill)
    assert (check.missing, check.mixed, check.quantity) == ([], False, pytest.approx(190))
    assert _factors(setup) == [10.8]


async def test_boiler_that_is_gone_misses_no_days(setup) -> None:
    """It was still there for a week after its last gas, but its lists said nothing any more."""
    await setup.start(billed("2025-11-01", 0.10, 1650.0, date(2025, 11, 1), date(2025, 11, 30)))
    tracker = setup.entry.runtime_data.gas
    old = Device("Old boiler", "m³", recorder_read=TODAY, last_seen=date(2025, 11, 20))
    for number in range(1, 14):
        for name in ("heating", "dhw"):
            old.circuit(name).days[date(2025, 11, number)] = Measured(1.0, "core_list")
    tracker.diary.devices["gone"] = old
    await setup.poll(local(TODAY, 13, 5))
    check = tracker.check_bill(tracker.tariffs[0].bill)
    assert (check.missing, check.quantity) == ([], 150 + 26)


async def test_factor_rests_while_the_month_runs(setup, writes) -> None:
    """The bill ends in this month, and its last days are only estimated: they move with every poll."""
    hass = setup.hass
    await setup.start(billed("2025-01-01", 0.10, 14000.0, date(2025, 1, 1), date(2025, 12, 5)))
    before = _factors(setup)
    now = local(TODAY, 15)
    features = setup.house.features(now)
    for feat in features:
        feat["properties"]["month"]["value"][0] += 3.0  # the list is a little ahead
        feat["properties"]["day"]["value"][5:] = [None] * 3
    setup.boiler.report(features, now)
    for circuit in setup.entry.runtime_data.gas.diary.devices[IDENT].circuits.values():
        for number in (1, 2, 3, 4, 5):
            circuit.days.pop(date(2025, 12, number), None)
    writes.clear()
    await setup.poll(now, report=False)
    assert _factors(setup) == before
    assert max(count for _, _, count in writes) < 15  # days of December, not of the whole year
    # In January they are closed, and the factor is worked out once more.
    await setup.poll(local(date(2026, 1, 2), 13))
    gas = 319 * 4 + 20 * 6
    assert _factors(setup) == [round(14000 / gas, 4)]
    assert hass.states.get("sensor.e3_vitodens_200_gas_cost_previous_month") is not None


async def test_second_tariff_gets_the_factor_that_applies(setup) -> None:
    """The bill ends in the running month. The first tariff keeps its factor; the form must not show another one."""
    hass = setup.hass
    first, last = date(2025, 1, 1), date(2025, 12, 2)
    await setup.start(billed("2025-01-01", 0.10, 14000.0, first, last))
    applied = setup.entry.runtime_data.gas.current_tariffs[0].factor
    now = local(TODAY, 15)
    features = setup.house.features(now)
    for feat in features:
        feat["properties"]["month"]["value"][0] += 3.0  # spread over 1 and 2 December
    setup.boiler.report(features, now)
    await setup.poll(now, report=False)
    tracker = setup.entry.runtime_data.gas
    fresh = tracker.check_bill(tracker.tariffs[0].bill).factor
    assert round(fresh, 3) != round(applied, 3)
    flow = hass.config_entries.subentries
    result = await flow.async_init((setup.entry.entry_id, "gas_tariff"), context={"source": "user"})
    bill = {"kwh": 14000.0, "from": first.isoformat(), "to": last.isoformat()}
    result = await flow.async_configure(result["flow_id"], {"valid_from": "2025-07-01", "price": 0.2, "bill": bill})
    assert result["description_placeholders"]["factor"] == f"{applied:.3f}"
    await flow.async_configure(result["flow_id"], {})
    await settle(hass)
    saved = [s.data["bill"]["factor"] for s in setup.entry.subentries.values() if s.data["valid_from"] == "2025-07-01"]
    assert saved == [applied]
    assert [t.factor for t in setup.entry.runtime_data.gas.current_tariffs] == [applied, applied]


async def test_hot_water_known_only_as_a_year(setup) -> None:
    """There is gas in the bill nobody knows the days of: no factor, but the costs go on as before."""
    house = setup.house

    def _features(now, unit="cubicMeter"):
        heating, hot_water = house.features(now, unit)
        hot_water["properties"] = {"year": hot_water["properties"]["year"]}
        return [heating, hot_water]

    setup.house = SimpleNamespace(features=_features)
    await setup.start(billed("2025-11-01", 0.10, 1650.0, date(2025, 11, 1), date(2025, 11, 30)))
    assert tracker_missing(setup) == 30
    assert _factors(setup) == [9.9]
    assert setup.state("gas_cost_previous_month").attributes["missing_days"] == 0


async def test_fuel_cell_with_entered_months(setup) -> None:
    """Heating and hot water are not all its gas. The year stays open for Viessmann's total, and there is no factor."""
    setup.house = House(_gas, circuits=("heating", "dhw", "total"), extra=2.0)
    await setup.start(billed("2024-01-01", 0.10, 10.8 * 366 * 6, date(2024, 1, 1), date(2024, 12, 31)))
    months = [{"month": f"2024-{m:02d}", "heating": 90.0, "hot_water": 30.0} for m in range(1, 12)]
    await _act(setup, "import_gas_months", months=months, dry_run=False)
    assert setup.state("gas_cost_previous_year").attributes["gas"] == 366 * 6.0
    assert tracker_missing(setup) == 335


async def test_diagnostics_keep_the_bill_private(setup) -> None:
    await setup.start(billed("2023-05-12", 0.10, 16123.0), billed("2025-11-01", 0.1, 1651.0, date(2025, 11, 1), date(2025, 11, 30)))
    costs = (await async_get_config_entry_diagnostics(setup.hass, setup.entry))["devices"][0]["gas_costs"]
    assert (costs["tariffs"], costs["tariffs_with_a_bill"], costs["bills_without_a_factor"]) == (2, 2, 1)
    text = json.dumps(costs, default=str)
    for secret in ("16123", "1651", "11.0", "9.9", "2023-05-12"):
        assert secret not in text
    assert IDENT not in text
