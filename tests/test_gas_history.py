"""Gas used in the previous day, week, month and year (issue #49)."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from custom_components.vicare_extras.descriptions import build_specs
from custom_components.vicare_extras.entity import ViCareExtrasEntity
from custom_components.vicare_extras.power_check import GAS_PREFIX, period_anchor

from .common import device, feature, num
from .gas_dumps import DUMPS, UNITS, arrays, dump

TS = "2026-03-10T12:00:00Z"
SUFFIXES = {"day": "previous_day", "week": "previous_week", "month": "previous_month", "year": "previous_year"}


def _gas(circuit: str = "heating", unit: str | None = "cubicMeter", **values: list) -> dict:
    """Made-up values in the structure of a newer boiler."""
    values = values or {"day": [1.0, 3.5, 4.25, 2.0], "month": [30.0, 120.5, 90.0]}
    props = {p: {"type": "array", "value": v, **({"unit": unit} if unit else {})} for p, v in values.items()}
    return feature(f"{GAS_PREFIX}{circuit}", props, timestamp=TS)


def _specs(*features: dict, calorific: float | None = None) -> dict:
    return {s.key: s for s in build_specs(device(list(features)), calorific)}


def _gas_specs(*features: dict, calorific: float | None = None) -> dict:
    return {k: s for k, s in _specs(*features, calorific=calorific).items() if k.startswith("gas_consumption_")}


def _on(day: date):
    return patch("custom_components.vicare_extras.descriptions._today", return_value=day)


@pytest.mark.parametrize("name", DUMPS)
async def test_closed_periods_of_real_devices(name: str) -> None:
    features = dump(name)
    specs = _gas_specs(*features.values())
    circuits = arrays(features)
    assert set(specs) == {f"gas_consumption_{c}_{s}" for c in circuits for s in SUFFIXES.values()}
    for circuit, props in circuits.items():
        feat = features[GAS_PREFIX + circuit]
        for period, suffix in SUFFIXES.items():
            spec = specs[f"gas_consumption_{circuit}_{suffix}"]
            assert (spec.unit, spec.device_class) == (
                UNITS[name],
                "gas" if UNITS[name] == "m³" else "energy",
            )
            assert spec.state_class is None
            assert spec.enabled_default == (period in ("day", "month"))
            values = props[period]["value"]
            with _on(period_anchor(feat)):
                assert spec.value_fn(feat) == round(values[1], 2)
                # Every closed period the device keeps, also 52 weeks and 2 years.
                history = spec.attrs_fn(feat)["history"]
                assert list(history.values()) == [round(v, 2) for v in values[1:]]


@pytest.mark.parametrize("name", ["Vitodens100NA", "Vitodens200W_B2HF", "Vitodens343F_B3UF", "VitovalorPT2"])
async def test_index_one_is_the_last_closed_period(name: str) -> None:
    """Viessmann's own summary names the same values "last month" and "last year"."""
    features = dump(name)
    for circuit in ("heating", "dhw"):
        props = features[GAS_PREFIX + circuit]["properties"]
        summary = features[f"{GAS_PREFIX}summary.{circuit}"]["properties"]
        assert props["month"]["value"][1] == summary["lastMonth"]["value"]
        assert props["year"]["value"][1] == summary["lastYear"]["value"]


async def test_dated_history() -> None:
    feat = _gas(day=[1.0, 3.5, 4.25], week=[4.0, 20.0, 21.0], month=[30.0, 120.5], year=[200.0, 900.0, 950.0])
    specs = _gas_specs(feat)
    with _on(date(2026, 3, 10)):
        histories = {p: specs[f"gas_consumption_heating_{s}"].attrs_fn(feat)["history"] for p, s in SUFFIXES.items()}
    assert histories == {
        "day": {"2026-03-09": 3.5, "2026-03-08": 4.25},
        "week": {"2026-W10": 20.0, "2026-W09": 21.0},
        "month": {"2026-02": 120.5},
        "year": {"2025": 900.0, "2024": 950.0},
    }


async def test_names() -> None:
    specs = _specs(_gas("heating"), _gas("dhw"), _gas("total"))
    assert specs["gas_consumption_heating_previous_day"].name == "Gas heating previous day"
    assert specs["gas_consumption_dhw_previous_month"].name == "Gas hot water previous month"
    assert specs["gas_consumption_total_previous_day"].name == "Gas total previous day"


@pytest.mark.parametrize("unit", [None, "gram"])
async def test_unit_is_never_guessed(unit: str | None) -> None:
    assert _gas_specs(_gas(unit=unit)) == {}


async def test_changed_unit_is_unknown_not_converted() -> None:
    feat = _gas()
    spec = _gas_specs(feat)["gas_consumption_heating_previous_day"]
    with _on(date(2026, 3, 10)):
        assert spec.value_fn(feat) == 3.5
        for unit in ("kilowattHour", None):
            changed = _gas(unit=unit)
            assert spec.value_fn(changed) is None
            assert "history" not in spec.attrs_fn(changed)


async def test_only_reported_arrays_get_entities() -> None:
    assert set(_gas_specs(_gas(month=[1.0, 2.0]))) == {"gas_consumption_heating_previous_month"}
    assert _gas_specs(feature(f"{GAS_PREFIX}heating", {}, timestamp=TS)) == {}
    assert _gas_specs({**_gas(), "isEnabled": False}) == {}
    # Some boilers (Vitodens 050-W, 100-W) only report the summary.
    summary = feature(f"{GAS_PREFIX}summary.heating", {"lastMonth": num(5, "cubicMeter")}, timestamp=TS)
    assert _gas_specs(summary) == {}


async def test_calorific_value_changes_nothing() -> None:
    feat = _gas()
    with _on(date(2026, 3, 10)):
        for calorific in (None, 11.5):
            specs = _gas_specs(feat, calorific=calorific)
            assert set(specs) == {"gas_consumption_heating_previous_day", "gas_consumption_heating_previous_month"}
            assert specs["gas_consumption_heating_previous_day"].unit == "m³"
            assert specs["gas_consumption_heating_previous_day"].value_fn(feat) == 3.5


async def test_stale_timestamp_and_short_array_are_unknown() -> None:
    feat = _gas(day=[1.0, 3.5], year=[200.0])
    specs = _gas_specs(feat)
    with _on(date(2026, 3, 11)):
        assert specs["gas_consumption_heating_previous_day"].value_fn(feat) is None
        assert specs["gas_consumption_heating_previous_day"].attrs_fn(feat) == {}
        assert specs["gas_consumption_heating_previous_year"].value_fn(feat) is None


async def test_untrusted_array_is_unknown() -> None:
    feat = _gas("total")
    dev = device([feat])
    spec = _gas_specs(feat)["gas_consumption_total_previous_day"]
    entity = ViCareExtrasEntity(MagicMock(data={dev.identifier: dev}), dev, spec)
    with _on(date(2026, 3, 10)):
        assert entity._raw_value() == 3.5
        for status in ("frozen", "inconsistent"):
            dev.array_status = {(f"{GAS_PREFIX}total", "day"): status}
            assert entity._raw_value() is None
            assert entity.extra_state_attributes == {"feature": f"{GAS_PREFIX}total", "array_check": status}


async def test_electricity_entities_do_not_change() -> None:
    """Same electricity entities with and without gas arrays on the device."""
    power = feature(
        "heating.power.consumption.total",
        {
            "day": {"type": "array", "value": [0.1, 0.2], "unit": "kilowattHour"},
            "week": {"type": "array", "value": [0.5] * 53, "unit": "kilowattHour"},
        },
        timestamp=TS,
    )

    def electricity(*features: dict) -> list[tuple]:
        with _on(date(2026, 3, 10)):
            return [
                (s.key, s.name, s.unit, s.device_class, s.enabled_default, s.value_fn(power), s.attrs_fn(power))
                for k, s in _specs(*features).items()
                if k.startswith("power_consumption_")
            ]

    before = electricity(power)
    assert [row[0] for row in before] == [
        "power_consumption_total_previous_day",
        "power_consumption_total_previous_week",
    ]
    assert electricity(power, _gas("heating"), _gas("dhw"), _gas("total")) == before
    assert len(before[1][-1]["history"]) == 4  # electricity keeps its limit
