"""What differs between the kinds of energy ViCare Extras works out costs for.

The calculation (costs.py), the diary (diary.py), the tracker (cost_tracker.py)
and the sensors (cost_sensors.py) are the same for all of them. The names of a
kind are in what is stored: diary file, statistics, unique IDs and tariffs.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .const import CONF_IMPORT_GAS, SUBENTRY_GAS_TARIFF
from .costs import CORE_LIST, CORE_SUMMARY, HEATING, HOT_WATER, KWH, M3, TOTAL
from .descriptions import array_unit, has_enabled, prop_unit
from .power_check import FUEL_CELL_PREFIX, GAS, PERIODS, Family

type Features = Mapping[str, dict[str, Any]]


def enabled(features: Features, name: str) -> dict[str, Any] | None:
    feature = features.get(name)
    return feature if feature is not None and feature.get("isEnabled", True) else None


# eq=False: compared and hashed as the object it is, so it can be a key.
@dataclass(frozen=True, eq=False)
class CostKind:
    """One kind of energy with tariffs."""

    # Names of Viessmann's values and of our statistics
    family: Family
    # Type of the config subentries with its tariffs
    subentry_type: str
    # Option to write its daily statistic; with a diary the tracker does that
    import_option: str
    # Units it is reported in, each with the smallest step of the API
    steps: Mapping[str, float]
    # "Today" sensors of the core integration by circuit, as (source, key), the best one first
    core_sensors: Mapping[str, tuple[tuple[str, str], ...]]
    # Whether heating + hot water is not all of it, so `total` counts
    needs_total: Callable[[Features], bool]
    # What the cost statistic of the total has in its name
    total_label: str

    @property
    def name(self) -> str:
        return self.family.name

    def unit(self, features: Features) -> str | None:
        """Unit the device reports it in, None without any data."""
        for circuit in (HEATING, HOT_WATER, TOTAL):
            found: list[str | None] = []
            if (feature := enabled(features, f"{self.family.prefix}{circuit}")) is not None:
                found = [array_unit(feature, period) for period in PERIODS]
            if (feature := enabled(features, f"{self.family.prefix}summary.{circuit}")) is not None:
                found.append(prop_unit(feature, "currentDay"))
            for unit in found:
                if unit in self.steps:
                    return unit
        return None


def _gas_needs_total(features: Features) -> bool:
    """A fuel cell burns some too."""
    return has_enabled(dict(features), FUEL_CELL_PREFIX) or not any(
        enabled(features, f"{GAS.prefix}{kind}{HEATING}") for kind in ("", "summary.")
    )


GAS_COSTS = CostKind(
    family=GAS,
    subentry_type=SUBENTRY_GAS_TARIFF,
    import_option=CONF_IMPORT_GAS,
    # Newer boilers m³, older ones kWh in whole numbers
    steps={M3: 0.1, KWH: 1.0},
    core_sensors={
        HEATING: (
            (CORE_LIST, "gas_consumption_heating_today"),
            (CORE_SUMMARY, "gas_summary_consumption_heating_currentday"),
        ),
        HOT_WATER: (
            (CORE_LIST, "hotwater_gas_consumption_today"),
            (CORE_SUMMARY, "hotwater_gas_summary_consumption_heating_currentday"),
        ),
        TOTAL: ((CORE_LIST, "gas_consumption_total_today"),),
    },
    needs_total=_gas_needs_total,
    total_label="total incl. standing charge",
)
COST_KINDS = (GAS_COSTS,)
