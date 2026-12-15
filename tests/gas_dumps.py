"""Gas arrays of nine devices from PyViCare's test data (tests/fixtures/gas_arrays.json).

Public dumps, reduced to heating.gas.consumption.* without the read times:
newer boilers report m³ with 5 to 9 weeks, older ones kWh with 53 weeks and 3
years. The four dumps of 2021 name the unit in a property of its own.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from custom_components.vicare_extras.power_check import GAS_PREFIX

_DUMPS: dict[str, list[dict[str, Any]]] = json.loads(
    (Path(__file__).parent / "fixtures" / "gas_arrays.json").read_text()
)
UNITS = {
    "Vitodens100NA": "m³",
    "Vitodens200W": "m³",
    "Vitodens200W_2": "kWh",
    "Vitodens200W_B2HF": "m³",
    "Vitodens300W": "kWh",
    "Vitodens300W_B3HF-19": "m³",
    "Vitodens333F": "kWh",
    "Vitodens343F_B3UF": "m³",
    "VitovalorPT2": "m³",
}
DUMPS = sorted(UNITS)


def dump(name: str) -> dict[str, dict[str, Any]]:
    """A fresh copy of one device's features by name."""
    return {f["feature"]: f for f in copy.deepcopy(_DUMPS[name])}


def arrays(features: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Properties of the features that carry arrays, by circuit."""
    return {
        name.removeprefix(GAS_PREFIX): f["properties"]
        for name, f in features.items()
        if name.startswith(GAS_PREFIX) and "summary" not in name
    }
