"""Which data points of a device neither the core nor ViCare Extras knows.

A data point is one property of one feature, written as the feature with its
numbers left out, a space and the property:
`heating.circuits.{n}.sensors.temperature.room status`. It is known when

1. it is in known_datapoints.json: seen in the public test data of PyViCare
   (scripts/known_datapoints.py writes that part) or entered by hand
   (`triaged`) after somebody reported it, or
2. an entity of ViCare Extras with a name of its own reads it. That is found
   out by letting the entities read the device, not from a second list, or
3. its feature is not in the list at all, but the core reads it: it is in
   const.COVERED_FEATURES or named in the code of the installed PyViCare, the
   library the core reads everything through. So a newer core needs no new list.

The generic diagnostics do not count: every new data point becomes one, and
this is about the ones worth a name. Features that are switched off,
deprecated or never shown (const.EXCLUDED) are left out, and so are properties
that only describe others (_DESCRIBES).

The list of new data points has names and types, never a value; how a value is
shown is up to datapoint_values.py. A part of a name that looks like an ID is
replaced, see _part().
"""

from __future__ import annotations

import ast
from collections.abc import ItemsView, Iterable, Iterator
import contextlib
from dataclasses import dataclass
import importlib.util
import json
import logging
from pathlib import Path
import re
from typing import Any

from .const import COVERED_FEATURES, is_excluded
from .coordinator import ExtrasDevice
from .descriptions import build_specs

_LOGGER = logging.getLogger(__name__)

KNOWN_FILE = Path(__file__).parent / "known_datapoints.json"

NUMBER = "{n}"
MASKED = "{id}"
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,59}")
_MAX_NAME_DIGITS = 3
_TYPES = frozenset({"array", "boolean", "number", "object", "Schedule", "string"})

# The unit of the values next to it, and when a list of values was read.
_DESCRIBES = re.compile(r"unit|\w+ValueReadAt")

# A feature name in the code of PyViCare.
_CODE_FEATURE = re.compile(r"[a-z][A-Za-z]*(\.([A-Za-z0-9_]+|\{n\}))+")


def _part(part: str) -> str:
    """One part of a feature name, or a property name, that is safe to show.

    Viessmann numbers circuits, burners or rooms. Anything longer than such a
    number, with many digits or with other characters may be a serial number,
    an address or a name somebody typed in.
    """
    if part.isascii() and part.isdigit():
        return NUMBER if len(part) <= _MAX_NAME_DIGITS else MASKED
    digits = sum(char.isdigit() for char in part)
    return part if _NAME.fullmatch(part) and digits <= _MAX_NAME_DIGITS else MASKED


def feature_name(feature: str) -> str:
    """The feature without its numbers and without anything that may be an ID."""
    return ".".join(NUMBER if part == NUMBER else _part(part) for part in feature.split("."))


def datapoint(feature: str, prop: str) -> str:
    return f"{feature_name(feature)} {_part(prop)}"


def _type_of(prop: dict[str, Any]) -> str:
    """The type Viessmann names, for example "string"; never the value."""
    name = prop.get("type")
    return name if isinstance(name, str) and name in _TYPES else "unknown"


@dataclass(frozen=True)
class Catalog:
    """What is known without looking at a device."""

    # feature -> its known properties
    listed: dict[str, frozenset[str]]
    # features named in the code of PyViCare
    library: frozenset[str] = frozenset()

    def knows(self, key: str) -> bool:
        feature, _, prop = key.partition(" ")
        if is_excluded(feature):
            return True
        if (props := self.listed.get(feature)) is not None:
            return prop in props
        return feature in COVERED_FEATURES or feature in self.library


def library_features(sources: Iterable[str]) -> set[str]:
    """Every feature name in Python code, with "{n}" for what an f-string fills in.

    That is the number of a circuit, a burner and so on. Where it is a name (a
    program), nothing matches: a program nobody has seen yet is new.
    """
    found: set[str] = set()
    for source in sources:
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
            elif isinstance(node, ast.JoinedStr):
                text = "".join(
                    str(part.value) if isinstance(part, ast.Constant) else NUMBER for part in node.values
                )
            else:
                continue
            if _CODE_FEATURE.fullmatch(text):
                found.add(feature_name(text))
    return found


def _library_sources() -> list[str]:
    spec = importlib.util.find_spec("PyViCare")
    folders = (spec.submodule_search_locations if spec else None) or []
    return [path.read_text(encoding="utf-8") for folder in folders for path in sorted(Path(folder).glob("*.py"))]


def load_catalog() -> Catalog:
    """Read the list and the installed PyViCare. Blocking: files are read."""
    data = json.loads(KNOWN_FILE.read_text(encoding="utf-8"))
    listed: dict[str, set[str]] = {}
    for part in ("pyvicare", "triaged"):
        for feature, props in data[part].items():
            listed.setdefault(feature, set()).update(props)
    try:
        library = library_features(_library_sources())
    except Exception as err:  # noqa: BLE001 - the list alone is good enough
        _LOGGER.debug("Cannot read the features PyViCare knows: %s", err)
        library = set()
    return Catalog(
        {feature: frozenset(props) for feature, props in listed.items()},
        frozenset(library),
    )


class _Watched(dict[str, Any]):
    """The properties of a feature; notes which ones are asked for."""

    def __init__(self, properties: dict[str, Any], read: set[str]) -> None:
        super().__init__(properties)
        self._read = read

    def get(self, key: str, default: Any = None) -> Any:
        self._read.add(key)
        return super().get(key, default)

    def items(self) -> ItemsView[str, Any]:  # type: ignore[override]
        """All of them, for the entities that show every property as an attribute."""
        self._read.update(self)
        return super().items()


def shown_datapoints(device: ExtrasDevice) -> set[str]:
    """The data points the named entities of ViCare Extras read from the device."""
    read: dict[str, set[str]] = {}
    watched: dict[str, dict[str, Any]] = {}
    for name, feature in device.features.items():
        properties = feature.get("properties")
        read[name] = set()
        watched[name] = {
            **feature,
            "properties": _Watched(properties if isinstance(properties, dict) else {}, read[name]),
        }
    for spec in build_specs(device):
        if spec.translation_key is None:
            continue  # a generic diagnostic
        inputs = [watched.get(name) for name in (spec.feature, *spec.inputs)]
        if None in inputs:
            continue
        for function in (spec.value_fn, spec.attrs_fn):
            if function is not None:
                # An odd value must not stop the check; the entity reports it.
                with contextlib.suppress(Exception):
                    function(*inputs)
    return {datapoint(name, prop) for name, props in read.items() for prop in props}


def properties_of(device: ExtrasDevice) -> Iterator[tuple[str, str, dict[str, Any]]]:
    """Feature, property and content of all that can be a new data point."""
    for name, feature in device.features.items():
        properties = feature.get("properties")
        if (
            not isinstance(name, str)
            or not isinstance(properties, dict)
            or not feature.get("isEnabled", True)
            or feature.get("deprecated")
            or is_excluded(name)
        ):
            continue
        for prop, content in properties.items():
            if isinstance(prop, str) and isinstance(content, dict) and not _DESCRIBES.fullmatch(prop):
                yield name, prop, content


def new_datapoints(device: ExtrasDevice, catalog: Catalog) -> dict[str, str]:
    """The data points of the device that nobody knows yet, with their type."""
    found: dict[str, str] = {}
    for name, prop, content in properties_of(device):
        key = datapoint(name, prop)
        if not catalog.knows(key):
            found[key] = _type_of(content)
    if found:
        # Only worked out when it matters: hardly any device gets here.
        for key in shown_datapoints(device):
            found.pop(key, None)
    return found
