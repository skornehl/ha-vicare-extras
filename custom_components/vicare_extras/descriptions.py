"""Which entities to create from a device's feature payload.

Two layers:
1. Curated specs: translated names, units, device classes, enabled by default
   where useful (heat production, malfunction, messages, hygiene, holiday,
   schedules, burner stop reasons, ...).
2. Generic specs: every remaining enabled feature property that the core
   integration does not already expose becomes a disabled diagnostic
   entity, so "everything the API offers" is reachable without code
   changes.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
import json
import re
from typing import Any

from homeassistant.util import dt as dt_util

from .const import (
    BURNER_RUNTIME,
    BURNER_STOP_DEFAULT_ON,
    BURNER_STOP_REASONS,
    MAX_LIST_ATTRIBUTE,
    UNITS,
    is_covered,
    is_excluded,
)
from .coordinator import ExtrasDevice
from .core_overlap import NO_OVERLAP, Overlap
from .power_check import ELECTRICITY, GAS, GAS_PREFIX, Family, is_number, period_anchor, period_label
from .schedules import format_day

# Features represented by writable entities (switch/number/select/time).
WRITABLE_FEATURES = {
    "heating.dhw.hygiene",
    "heating.dhw.hygiene.trigger",
    "heating.dhw.temperature.hygiene",
}

Feature = dict[str, Any]


def prop(feature: Feature, name: str) -> Any:
    """Return the raw value of one property, or None."""
    p = (feature.get("properties") or {}).get(name)
    return p.get("value") if isinstance(p, dict) else None


def prop_unit(feature: Feature, name: str) -> str | None:
    """Return the unit of one property; None without one or if it is no text."""
    p = (feature.get("properties") or {}).get(name)
    unit = p.get("unit") if isinstance(p, dict) else None
    return UNITS.get(unit, unit) if unit and isinstance(unit, str) else None


@dataclass(frozen=True)
class Spec:
    """One entity to create."""

    key: str  # unique-id suffix
    platform: str  # "sensor" | "binary_sensor"
    name: str
    feature: str
    # Called with the main feature, then one argument per entry of `inputs`.
    value_fn: Callable[..., Any]
    attrs_fn: Callable[..., dict[str, Any]] | None = None
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    enabled_default: bool = True
    diagnostic: bool = False
    # Translated entity name (translations/*.json, entity.<platform>.<key>);
    # `name` is the English fallback and the name of generic diagnostics.
    # Icons come from icons.json by the same key.
    translation_key: str | None = None
    placeholders: dict[str, str] | None = None
    # Further features value_fn and attrs_fn get after the main one; the
    # value is unknown while one of them is missing.
    inputs: tuple[str, ...] = ()
    # Electricity or gas array (day/week/month/year) of `feature` the value
    # comes from; unknown while power_check.py flags it as frozen or inconsistent.
    array: str | None = None
    # The value is unknown while the device has an enabled feature whose name
    # starts with this prefix (checked on every poll, not only at setup).
    excluded_by: str | None = None


def has_enabled(features: dict[str, Feature], prefix: str) -> bool:
    """Whether any enabled feature's name starts with `prefix`."""
    return any(name.startswith(prefix) and f.get("isEnabled", True) for name, f in features.items())


def as_number(value: Any) -> int | float | None:
    """A value as the state of a number; None if it is none."""
    return value if is_number(value) else None


def as_bool(value: Any) -> bool | None:
    """A value as on or off; None for text and lists, which would all be on."""
    return bool(value) if isinstance(value, bool) or is_number(value) else None


def _number(name: str) -> Callable[[Feature], int | float | None]:
    return lambda f: as_number(prop(f, name))


def _active(f: Feature) -> Any:
    return prop(f, "active")


# Attributes above ~16 KiB are not recorded; stay well below.
_MAX_ATTRIBUTE_JSON = 8192


def bounded(value: Any) -> tuple[Any, bool]:
    """Return (value, truncated) with lists cut to MAX_LIST_ATTRIBUTE items.

    Anything still too large for the recorder is dropped (None, True).
    """
    truncated = False
    if isinstance(value, list) and len(value) > MAX_LIST_ATTRIBUTE:
        value, truncated = value[:MAX_LIST_ATTRIBUTE], True
    try:
        size = len(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return None, True
    if size > _MAX_ATTRIBUTE_JSON:
        return None, True
    return value, truncated


def _entries_attrs(f: Feature) -> dict[str, Any]:
    entries, truncated = bounded(prop(f, "entries"))
    attrs: dict[str, Any] = {"entries": entries}
    if truncated:
        total = prop(f, "entries")
        attrs["entries_total"] = len(total) if isinstance(total, list) else None
    return attrs


def _estimate_note(f: Feature) -> dict[str, Any]:
    return {"note": "Viessmann estimate: gas m³ × 10 kWh/m³, not measured"}


# --- electricity and gas history: heating.power.consumption.{heating,dhw,
# total} (heat pumps) and heating.gas.consumption.{heating,dhw,total} carry
# `day` (8), `week` (5 to 53), `month` (13) and `year` (2 or 3) arrays, newest
# first. Index 0 is the period of the feature's own `timestamp`
# (checked against two diagnostics of a Vitocal 250-A: the arrays shift at
# local midnight, weeks start on Monday). The `...ValueReadAt` properties lag
# behind and are only passed through as attributes. Viessmann sometimes stops
# moving an array while its timestamp stays current; power_check.py finds
# those (and arrays that do not add up), the entity is then unknown.
POWER_PERIODS = (
    # array, key suffix, English label, max history entries of electricity
    # (gas shows all the device keeps)
    ("day", "previous_day", "previous day", 8),
    ("week", "previous_week", "previous week", 5),
    ("month", "previous_month", "previous month", 13),
    ("year", "previous_year", "previous year", 2),
)


def _current(period: str, anchor: date | None) -> bool:
    """Whether index 0 is the running period, so index 1 is the one before.

    An older timestamp may name a period the array has already moved past
    (or not yet left), so neither the value nor its labels are certain then.
    """
    return anchor is not None and period_label(period, anchor, 0) == period_label(period, _today(), 0)


# Device class by unit of a consumption array. Gas is reported in m³ or kWh and
# shown as reported; any other unit, or none, gets no entity.
CONSUMPTION_CLASSES = {"kWh": "energy", "m³": "gas"}


def array_unit(f: Feature, period: str) -> str | None:
    """Unit of one array.

    It is on the array itself; payloads of 2021 had one property `unit` for
    all arrays of the feature instead.
    """
    unit = prop(f, "unit")
    return prop_unit(f, period) or (UNITS.get(unit) if isinstance(unit, str) else None)


def _period_value(period: str, index: int, unit: str | None = None) -> Callable[[Feature], Any]:
    """The value at `index`; unknown if the array is no longer in `unit`."""

    def value(f: Feature) -> Any:
        if not _current(period, period_anchor(f)) or (unit and array_unit(f, period) != unit):
            return None
        values = prop(f, period)
        if not isinstance(values, list) or len(values) <= index:
            return None
        value = values[index]
        return round(value, 2) if is_number(value) else None

    return value


def _today() -> date:
    return dt_util.now().date()


def _period_attrs(
    period: str, limit: int | None, unit: str | None = None
) -> Callable[[Feature], dict[str, Any]]:
    def attrs(f: Feature) -> dict[str, Any]:
        anchor = period_anchor(f)
        values = prop(f, period)
        # Closed periods only (index >= 1): the running one changes with every
        # poll, and any attribute change makes the recorder write a new row.
        out: dict[str, Any] = {}
        # Dates only while the timestamp is in the running period (see _current).
        if anchor is not None and _current(period, anchor):
            out["period"] = period_label(period, anchor, 1)
            if isinstance(values, list) and (unit is None or array_unit(f, period) == unit):
                out["history"] = {
                    period_label(period, anchor, i): round(v, 2)
                    for i, v in enumerate(values[:limit])
                    if i >= 1 and is_number(v)
                }
        read_at = prop(f, f"{period}ValueReadAt")
        if read_at:
            out["value_read_at"] = read_at
        return out

    return attrs


def _same_period(period: str, heat: Feature, power: Feature) -> bool:
    """Both summaries already moved on to the same month/year.

    They update separately (minutes to hours apart); right after a month or
    year change one may still report the period before.
    """
    a, b = period_anchor(heat), period_anchor(power)
    if a is None or b is None:
        return False
    if period == "lastMonth":
        return (a.year, a.month) == (b.year, b.month)
    return a.year == b.year


def _cop(period: str) -> Callable[[Feature, Feature], Any]:
    """Heat produced / electricity used over one closed summary period."""

    def value(heat: Feature, power: Feature) -> Any:
        if not _same_period(period, heat, power):
            return None
        produced, used = prop(heat, period), prop(power, period)
        if not is_number(produced) or not is_number(used) or used <= 0:
            return None
        return round(produced / used, 2)

    return value


def _cop_attrs(period: str) -> Callable[[Feature, Feature], dict[str, Any]]:
    """The inputs of the COP, only while both cover the same period."""

    def attrs(heat: Feature, power: Feature) -> dict[str, Any]:
        if not _same_period(period, heat, power):
            return {}
        return {"heat_kwh": prop(heat, period), "electricity_kwh": prop(power, period)}

    return attrs


def _count_entries(f: Feature) -> int | None:
    entries = prop(f, "entries")
    return len(entries) if isinstance(entries, list) else None


def _schedule_attrs(f: Feature) -> dict[str, Any]:
    return {"entries": prop(f, "entries")}


def _schedule_today(f: Feature) -> str | None:
    entries = prop(f, "entries")
    if not isinstance(entries, dict):
        return None
    day = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][dt_util.now().weekday()]
    try:
        return format_day(entries.get(day) or [])
    except (AttributeError, TypeError):
        return None  # not the list of slots it should be


def _holiday_attrs(f: Feature) -> dict[str, Any]:
    return {"start": prop(f, "start") or None, "end": prop(f, "end") or None}


# Statistics features (device.timeseries.ignitionTimeSteps, ...): one count
# and one last timestamp per class, `countOne`/`timestampOne` and so on.
# Viessmann does not document the class boundaries.
_CLASS_WORDS = ("One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten")


def _classes(f: Feature) -> list[tuple[int, Any, str | None]]:
    out = []
    for n, word in enumerate(_CLASS_WORDS, 1):
        count = prop(f, f"count{word}")
        if count is None:
            continue
        last = prop(f, f"timestamp{word}")
        # 1970-01-01 stands for "never".
        out.append((n, count, last if isinstance(last, str) and not last.startswith("1970-") else None))
    return out


def _classes_total(f: Feature) -> int | float | None:
    counts = [c for _, c, _ in _classes(f) if is_number(c)]
    return sum(counts) if counts else None


def _classes_attrs(f: Feature) -> dict[str, Any]:
    attrs: dict[str, Any] = {}
    for n, count, last in _classes(f):
        attrs[f"class_{n}"] = count
        attrs[f"class_{n}_last"] = last
    lasts = [last for _, _, last in _classes(f) if last]
    attrs["last"] = max(lasts) if lasts else None
    return attrs


def _pressure_range(f: Feature) -> tuple[float | None, float | None]:
    """Normal range of the system pressure: default pressure +- normal delta."""
    default, delta = prop(f, "defaultPressure"), prop(f, "normalPressureDelta")
    if not is_number(default) or not is_number(delta):
        return None, None
    return round(default - delta, 2), round(default + delta, 2)


def _pressure_outside(f: Feature, supply: Feature) -> bool | None:
    low, high = _pressure_range(f)
    value = prop(supply, "value")
    if low is None or high is None or not is_number(value):
        return None
    return not low <= value <= high


def _pressure_attrs(f: Feature, supply: Feature) -> dict[str, Any]:
    low, high = _pressure_range(f)
    return {
        "pressure": prop(supply, "value"),
        "lower_limit": low,
        "upper_limit": high,
        "default_pressure": prop(f, "defaultPressure"),
        "normal_pressure_delta": prop(f, "normalPressureDelta"),
        "maximum_pressure": prop(f, "maximumPressure"),
        "error_threshold": prop(f, "errorThreshold"),
    }


def _limit_attrs(f: Feature) -> dict[str, Any]:
    return {"minimum_limit": prop(f, "minimumLimit"), "maximum_limit": prop(f, "maximumLimit")}


def _energy_saving_attrs(f: Feature) -> dict[str, Any]:
    return {"reason": prop(f, "reason"), "demand": prop(f, "demand")}


ENERGY_SAVING_PROGRAMS = {
    "reducedEnergySaving": "Energy saving mode",
    "normalEnergySaving": "Energy saving mode normal",
    "comfortEnergySaving": "Energy saving mode comfort",
    "reducedCoolingEnergySaving": "Cooling energy saving mode reduced",
    "normalCoolingEnergySaving": "Cooling energy saving mode normal",
    "comfortCoolingEnergySaving": "Cooling energy saving mode comfort",
}


def _history(feats: dict[str, Feature], family: Family) -> list[Spec]:
    """Consumption in the previous day/week/month/year, with the array as dated history."""
    key, name = {"electricity": ("power", "Electricity"), "gas": ("gas", "Gas")}[family.name]
    specs: list[Spec] = []
    for circuit, label in (("heating", "heating"), ("dhw", "hot water"), ("total", "total")):
        fname = f"{family.prefix}{circuit}"
        feature = feats.get(fname)
        if feature is None or not feature.get("isEnabled", True):
            continue
        for period, suffix, plabel, limit in POWER_PERIODS:
            # The property, not its value: an array that is still empty
            # on the first poll must not keep the sensor away for good.
            if period not in (feature.get("properties") or {}):
                continue
            # Electricity is always in kWh; gas is checked again on every poll.
            unit = array_unit(feature, period) if family is GAS else "kWh"
            if unit is None or unit not in CONSUMPTION_CLASSES:
                continue
            gas_unit = unit if family is GAS else None
            specs.append(
                Spec(
                    key=f"{key}_consumption_{circuit}_{suffix}",
                    platform="sensor",
                    name=f"{name} {label} {plabel}",
                    feature=fname,
                    value_fn=_period_value(period, 1, gas_unit),
                    attrs_fn=_period_attrs(period, None if family is GAS else limit, gas_unit),
                    array=period,
                    unit=unit,
                    device_class=CONSUMPTION_CLASSES[unit],
                    enabled_default=period in ("day", "month"),
                )
            )
    return specs


def _curated(dev: ExtrasDevice) -> list[Spec]:
    feats = dev.features
    specs: list[Spec] = []

    def has(name: str) -> bool:
        return name in feats and feats[name].get("isEnabled", True)

    # --- heat produced (kWh). On gas boilers Viessmann derives this as gas
    # m³ x 10 kWh/m³, an estimate, not a measurement (see _gas_energy); heat
    # pumps report their own value, so the note is only added with gas data.
    gas = has_enabled(feats, GAS_PREFIX)
    for circuit, label in (("heating", "heating"), ("dhw", "hot water")):
        fname = f"heating.heat.production.summary.{circuit}"
        if not has(fname):
            continue
        for p, plabel, total, on in (
            ("currentDay", "today", True, True),
            ("lastSevenDays", "last 7 days", False, False),
            ("currentMonth", "this month", True, True),
            ("lastMonth", "last month", False, False),
            ("currentYear", "this year", True, True),
            ("lastYear", "last year", False, False),
        ):
            specs.append(
                Spec(
                    key=f"heat_production_{circuit}_{p}",
                    platform="sensor",
                    name=f"Heat produced {label} {plabel}",
                    feature=fname,
                    value_fn=_number(p),
                    unit="kWh",
                    device_class="energy" if total else None,
                    state_class="total_increasing" if total else None,
                    enabled_default=on,
                    attrs_fn=_estimate_note if gas else None,
                )
            )

    # --- electricity and gas used in the closed periods. The core shows the
    # running ones of the same features.
    specs += _history(feats, ELECTRICITY)
    specs += _history(feats, GAS)

    # --- seasonal performance (COP) over closed periods: heat produced /
    # electricity used, both from Viessmann's summaries. Heat pumps only: gas
    # boilers report both features too, but their electricity is just the
    # auxiliary power (a Vitodens 200 would show a "COP" of ~70).
    for circuit, label in (("heating", "heating"), ("dhw", "hot water")):
        heat = f"heating.heat.production.summary.{circuit}"
        power = f"heating.power.consumption.summary.{circuit}"
        if gas or not (has(heat) and has(power)):
            continue
        for period, suffix, plabel in (
            ("lastMonth", "last_month", "last month"),
            ("lastYear", "last_year", "last year"),
        ):
            specs.append(
                Spec(
                    key=f"cop_{circuit}_{suffix}",
                    platform="sensor",
                    name=f"COP {label} {plabel}",
                    feature=heat,
                    value_fn=_cop(period),
                    attrs_fn=_cop_attrs(period),
                    state_class="measurement",
                    inputs=(power,),
                    # Gas data can appear after setup; the entity then stays
                    # but shows unknown instead of a boiler "COP".
                    excluded_by=GAS_PREFIX,
                )
            )

    # --- hydraulic separator: the core sensor reads it on gas boilers only
    # from PyViCare 2.66.0 (HA 2026.12) on; before that only on fuel cells.
    fname = "heating.sensors.temperature.hydraulicSeparator"
    if has(fname):
        specs.append(
            Spec(
                key="hydraulic_separator_temperature",
                platform="sensor",
                name="Hydraulic separator temperature",
                feature=fname,
                value_fn=_number("value"),
                unit="°C",
                device_class="temperature",
                state_class="measurement",
            )
        )

    # --- target supply temperature per heating circuit. The core integration
    # only calls PyViCare's getTargetTemperature() on the device object
    # (GLOBAL_SENSORS), where it has no circuit, so on gas boilers the
    # circuit's flow set point is never exposed. Same for the internal pump.
    for fname in sorted(feats):
        m = re.fullmatch(r"heating\.circuits\.([^.]+)\.temperature", fname)
        if not m or not has(fname):
            continue
        specs.append(
            Spec(
                key=f"circuit_{m.group(1)}_target_supply_temperature",
                platform="sensor",
                name=f"Target supply temperature circuit {m.group(1)}",
                feature=fname,
                value_fn=_number("value"),
                unit="°C",
                device_class="temperature",
                state_class="measurement",
            )
        )

    # --- internal boiler pump: running and its set output in percent
    fname = "heating.boiler.pumps.internal"
    if has(fname):
        specs.append(
            Spec(
                key="boiler_pump_internal",
                platform="binary_sensor",
                name="Internal boiler pump",
                feature=fname,
                value_fn=_status_on,
                device_class="running",
            )
        )
    fname = "heating.boiler.pumps.internal.target"
    if has(fname):
        specs.append(
            Spec(
                key="boiler_pump_internal_target",
                platform="sensor",
                name="Boiler pump target output",
                feature=fname,
                value_fn=_number("value"),
                unit="%",
                state_class="measurement",
            )
        )

    # --- malfunction / locks
    for fname, key, name, dclass, enabled in (
        ("device.lock.malfunction", "malfunction", "Malfunction", "problem", True),
        ("device.lock.external", "device_external_lock", "External lock device", None, True),
        # Deprecated by Viessmann (removal 2024-09-15), replaced by device.lock.external.
        ("heating.external.lock", "heating_external_lock", "External lock heating", None, False),
    ):
        if has(fname):
            specs.append(
                Spec(
                    key=key,
                    platform="binary_sensor",
                    name=name,
                    feature=fname,
                    value_fn=_active,
                    device_class=dclass,
                    enabled_default=enabled,
                )
            )

    # --- messages (status / service / info)
    for kind, name in (
        ("status", "Status messages"),
        ("service", "Service messages"),
        ("info", "Info messages"),
    ):
        fname = f"device.messages.{kind}.raw"
        if has(fname):
            specs.append(
                Spec(
                    key=f"messages_{kind}",
                    platform="sensor",
                    name=name,
                    feature=fname,
                    value_fn=_count_entries,
                    attrs_fn=_entries_attrs,
                    state_class="measurement",
                )
            )

    # --- burner stops (heating + dhw): one counter per stop reason, plus the
    # burner runtime over the same stops. "AllStops" counts since the counter
    # reset; "LastStops" covers the most recent stops (46 on a Vitodens 200),
    # not a time window, so those values can fall.
    for prefix, label, rt_label, default_on in (
        ("device.timeseries.burner.stops", "Burner stops", "Burner runtime", True),
        ("device.timeseries.dhw.burner.stops", "Burner stops hot water", "Burner runtime hot water", False),
    ):
        if not has(prefix):
            continue
        props = feats[prefix].get("properties") or {}
        key_base = f"{prefix.split('.')[2]}_stops"
        windows = (
            ("AllStops", "total", "total_increasing"),
            ("LastStops", "last stops", None),
        )
        for reason, rlabel in BURNER_STOP_REASONS.items():
            for suffix, slabel, sclass in windows:
                pname = f"{reason}{suffix}"
                if pname not in props:
                    continue
                specs.append(
                    Spec(
                        key=f"{key_base}_{reason}_{suffix.lower()}",
                        platform="sensor",
                        name=f"{label}: {rlabel} ({slabel})",
                        feature=prefix,
                        value_fn=_number(pname),
                        state_class=sclass,
                        enabled_default=default_on
                        and suffix == "AllStops"
                        and reason in BURNER_STOP_DEFAULT_ON,
                        diagnostic=True,
                    )
                )
        # `time{All,Last}Stops`: burner runtime in seconds, not a stop reason.
        # The key keeps "time" so existing entities keep their unique_id.
        for suffix, slabel, sclass in windows:
            pname = f"{BURNER_RUNTIME}{suffix}"
            if pname not in props:
                continue
            specs.append(
                Spec(
                    key=f"{key_base}_{BURNER_RUNTIME}_{suffix.lower()}",
                    platform="sensor",
                    name=f"{rt_label} ({slabel})",
                    feature=prefix,
                    value_fn=_number(pname),
                    unit="s",
                    device_class="duration",
                    state_class=sclass,
                    enabled_default=False,
                    diagnostic=True,
                )
            )

    # --- DHW hygiene (legionella protection): enabled/temperature/time are
    # writable entities (switch, number, select, time); only "running" is
    # read-only here.
    if has("heating.dhw.hygiene"):
        specs.append(
            Spec(
                key="dhw_hygiene_active",
                platform="binary_sensor",
                name="Legionella protection running",
                feature="heating.dhw.hygiene",
                value_fn=_active,
                device_class="running",
            )
        )

    # --- holiday programs
    for fname, key, name in (
        ("heating.operating.programs.holiday", "holiday", "Holiday"),
        ("heating.operating.programs.holidayAtHome", "holiday_at_home", "Holiday at home"),
    ):
        if has(fname):
            specs.append(
                Spec(
                    key=key,
                    platform="binary_sensor",
                    name=name,
                    feature=fname,
                    value_fn=_active,
                    attrs_fn=_holiday_attrs,
                )
            )

    # --- schedules and programs per circuit
    for fname in sorted(feats):
        m = re.fullmatch(r"heating\.circuits\.(\d+)\.heating\.schedule", fname)
        if m and has(fname):
            specs.append(
                Spec(
                    key=f"circuit_{m[1]}_schedule",
                    platform="binary_sensor",
                    name=f"Schedule circuit {m[1]}",
                    feature=fname,
                    value_fn=_active,
                    attrs_fn=_schedule_attrs,
                )
            )
        m = re.fullmatch(
            r"heating\.circuits\.(\d+)\.operating\.programs\."
            r"(forcedLastFromSchedule|summerEco|" + "|".join(ENERGY_SAVING_PROGRAMS) + ")",
            fname,
        )
        if m and has(fname):
            label = {
                "forcedLastFromSchedule": "Forced operation by schedule",
                "summerEco": "Summer eco",
                **ENERGY_SAVING_PROGRAMS,
            }[m[2]]
            specs.append(
                Spec(
                    key=f"circuit_{m[1]}_program_{m[2]}",
                    platform="binary_sensor",
                    name=f"{label} circuit {m[1]}",
                    feature=fname,
                    value_fn=_active,
                    attrs_fn=_energy_saving_attrs if m[2] in ENERGY_SAVING_PROGRAMS else None,
                    # summerEco is deprecated by Viessmann, replaced by reducedEnergySaving and eco.
                    enabled_default=m[2] != "summerEco",
                )
            )
    for fname in sorted(feats):
        m = re.fullmatch(r"heating\.circuits\.(\d+)\.heating\.schedule", fname)
        schedule = f"circuit {m[1]}" if m else {
            "heating.dhw.schedule": "hot water",
            "heating.dhw.pumps.circulation.schedule": "circulation",
        }.get(fname)
        if schedule and has(fname):
            specs.append(
                Spec(
                    key=f"{_slug(fname)}_today",
                    platform="sensor",
                    name=f"Schedule {schedule} today",
                    feature=fname,
                    value_fn=_schedule_today,
                )
            )
    for fname, key, name in (
        ("heating.dhw.schedule", "dhw_schedule", "Schedule hot water"),
        (
            "heating.dhw.pumps.circulation.schedule",
            "circulation_schedule",
            "Schedule circulation",
        ),
    ):
        if has(fname):
            specs.append(
                Spec(
                    key=key,
                    platform="binary_sensor",
                    name=name,
                    feature=fname,
                    value_fn=_active,
                    attrs_fn=_schedule_attrs,
                )
            )

    # --- boiler target temperature
    if has("heating.boiler.temperature"):
        specs.append(
            Spec(
                key="boiler_target_temperature",
                platform="sensor",
                name="Boiler target temperature",
                feature="heating.boiler.temperature",
                value_fn=_number("value"),
                unit="°C",
                device_class="temperature",
                state_class="measurement",
            )
        )
    return specs + _more(dev, has) + _more_boiler(dev, has)


def _temperature(key: str, name: str, feature: str, prop_name: str = "value", **kw: Any) -> Spec:
    return Spec(
        key=key,
        platform="sensor",
        name=name,
        feature=feature,
        value_fn=_number(prop_name),
        unit="°C",
        device_class="temperature",
        **kw,
    )


def _more(dev: ExtrasDevice, has: Callable[[str], bool]) -> list[Spec]:
    """Data points from the Viessmann data point list (2026-12).

    Read-only. Values that are fixed by the installation are diagnostics.
    """
    feats = dev.features
    specs: list[Spec] = []

    # --- per heating circuit
    for fname in sorted(feats):
        if not has(fname):
            continue
        m = re.fullmatch(r"heating\.circuits\.(\d+)\.configuration\.summerEco\.absolute", fname)
        if m:
            specs.append(
                Spec(
                    key=f"circuit_{m[1]}_summer_eco_function",
                    platform="binary_sensor",
                    name=f"Summer eco function circuit {m[1]}",
                    feature=fname,
                    value_fn=_active,
                )
            )
            specs.append(
                _temperature(
                    f"circuit_{m[1]}_summer_eco_threshold",
                    f"Summer eco threshold circuit {m[1]}",
                    fname,
                    "threshold",
                )
            )
        m = re.fullmatch(r"heating\.circuits\.(\d+)\.temperature\.levels", fname)
        if m:
            for p, label in (("min", "Minimum"), ("max", "Maximum")):
                specs.append(
                    _temperature(
                        f"circuit_{m[1]}_supply_temperature_{p}",
                        f"{label} supply temperature circuit {m[1]}",
                        fname,
                        p,
                    )
                )
        m = re.fullmatch(r"heating\.burners\.(\d+)\.demand\.temperature", fname)
        if m:
            specs.append(
                _temperature(
                    f"burner_{m[1]}_demand_temperature",
                    f"Burner {m[1]} target temperature",
                    fname,
                    state_class="measurement",
                )
            )

    # --- temperatures
    for fname, key, name, extra in (
        # "Set temperature of the primary heating circuit" (Viessmann).
        ("heating.boiler.temperature.current", "primary_circuit_target_temperature",
         "Primary circuit target temperature", {}),
        # The outside temperature with the configured damping applied.
        ("heating.calculated.temperature.outside", "calculated_outside_temperature",
         "Calculated outside temperature", {}),
        ("heating.sensors.temperature.allengra", "allengra_return_temperature",
         "Allengra return temperature", {"attrs_fn": lambda f: {"status": prop(f, "status")}}),
    ):
        if has(fname):
            specs.append(_temperature(key, name, fname, "value", state_class="measurement", **extra))

    fname = "heating.configuration.temperature.outside.DampingFactor"
    if has(fname):
        unit = prop_unit(feats[fname], "value")
        specs.append(
            Spec(
                key="outside_temperature_damping",
                platform="sensor",
                name="Outside temperature damping",
                feature=fname,
                value_fn=_number("value"),
                unit=unit,
                device_class="duration" if unit in ("s", "min", "h") else None,
                diagnostic=True,
            )
        )

    # --- hot water
    fname = "heating.dhw.temperature.hysteresis"
    # switchOnValue/switchOffValue are numbers in the core integration; the
    # single value of heat pumps such as the Vitocal 200-S is not.
    if has(fname) and prop(feats[fname], "value") is not None:
        specs.append(
            Spec(
                key="dhw_hysteresis",
                platform="sensor",
                name="Hot water hysteresis",
                feature=fname,
                value_fn=_number("value"),
                unit="K",
                attrs_fn=lambda f: {
                    "switch_on_value": prop(f, "switchOnValue"),
                    "switch_off_value": prop(f, "switchOffValue"),
                },
                diagnostic=True,
            )
        )
    fname = "heating.dhw.temperature.levels"
    if has(fname):
        for p, label in (("min", "minimum"), ("max", "maximum"), ("default", "default")):
            specs.append(
                _temperature(f"dhw_temperature_{p}", f"Hot water {label} temperature", fname, p, diagnostic=True)
            )
    fname = "heating.dhw.scaldProtection"
    if has(fname):
        specs.append(
            Spec(
                key="dhw_scald_protection",
                platform="binary_sensor",
                name="Scald protection",
                feature=fname,
                value_fn=_active,
            )
        )

    # --- system pressure: outside the normal range Viessmann configures
    # (default pressure +- normal delta, 1.0 to 2.0 bar on a Vitodens 200).
    fname = "heating.configuration.pressure.total"
    if has(fname):
        specs.append(
            Spec(
                key="system_pressure_outside_normal_range",
                platform="binary_sensor",
                name="System pressure outside normal range",
                feature=fname,
                value_fn=_pressure_outside,
                attrs_fn=_pressure_attrs,
                device_class="problem",
                inputs=("heating.sensors.pressure.supply",),
            )
        )

    # --- statistics: total count, per class count and last time as attributes
    for fname, key, name in (
        ("device.timeseries.ignitionTimeSteps", "ignition_time_statistics", "Ignition time statistics"),
        ("device.timeseries.monitoringIonization", "ionization_monitoring_statistics",
         "Ionization monitoring statistics"),
        ("device.timeseries.water.pressure.peaks", "water_pressure_peaks", "Water pressure peaks"),
    ):
        if has(fname):
            specs.append(
                Spec(
                    key=key,
                    platform="sensor",
                    name=name,
                    feature=fname,
                    value_fn=_classes_total,
                    attrs_fn=_classes_attrs,
                    state_class="measurement",
                    diagnostic=True,
                )
            )

    # --- installation configuration
    for fname, key, name in (
        ("heating.configuration.bufferCylinderSize", "buffer_cylinder_size", "Buffer cylinder size"),
        ("heating.configuration.centralHeatingCylinderSize", "central_heating_cylinder_size",
         "Central heating cylinder size"),
        ("heating.configuration.dhwCylinderSize", "dhw_cylinder_size", "Hot water cylinder size"),
    ):
        if has(fname):
            specs.append(
                Spec(
                    key=key,
                    platform="sensor",
                    name=name,
                    feature=fname,
                    value_fn=_number("value"),
                    unit="L",
                    device_class="volume_storage",
                    diagnostic=True,
                )
            )
    fname = "heating.configuration.houseHeatingLoad"
    if has(fname):
        specs.append(
            Spec(
                key="house_heating_load",
                platform="sensor",
                name="House heating load",
                feature=fname,
                value_fn=_number("value"),
                # Per square meter and year (Viessmann).
                unit="kWh/(m²·a)",
                diagnostic=True,
            )
        )
    fname = "heating.configuration.houseOrientation"
    if has(fname):
        for p in ("horizontal", "vertical"):
            specs.append(
                Spec(
                    key=f"house_orientation_{p}",
                    platform="sensor",
                    name=f"House orientation {p}",
                    feature=fname,
                    value_fn=_number(p),
                    unit="°",
                    diagnostic=True,
                )
            )
    # heating.configuration.gasType is deprecated in favour of
    # heating.gas.configuration.type; one entity for whichever is there.
    for fname in ("heating.gas.configuration.type", "heating.configuration.gasType"):
        if has(fname):
            specs.append(
                Spec(
                    key="gas_type",
                    platform="sensor",
                    name="Gas type",
                    feature=fname,
                    value_fn=lambda f: _as_text(prop(f, "value")),
                    diagnostic=True,
                )
            )
            break
    for fname, key, name in (
        ("heating.configuration.internalPumps", "internal_pump_default_limit", "Internal pump default limit"),
        ("heating.configuration.dhwCylinderPump", "dhw_cylinder_pump_default_limit",
         "Hot water cylinder pump default limit"),
    ):
        if has(fname):
            specs.append(
                Spec(
                    key=key,
                    platform="sensor",
                    name=name,
                    feature=fname,
                    value_fn=_number("defaultLimit"),
                    attrs_fn=_limit_attrs,
                    unit="%",
                    diagnostic=True,
                )
            )
    return specs


def _status_on(f: Feature) -> bool | None:
    status = prop(f, "status")
    return status == "on" if isinstance(status, str) else None


def _status_attrs(f: Feature) -> dict[str, Any]:
    return {"status": prop(f, "status")}


def _other_attrs(f: Feature, *skip: str) -> dict[str, Any]:
    """Every property except `skip`, as attributes (short values only)."""
    attrs: dict[str, Any] = {}
    for name, p in (f.get("properties") or {}).items():
        if name in skip or not isinstance(p, dict):
            continue
        value, truncated = bounded(p.get("value"))
        attrs[_slug(re.sub(r"(?<!^)(?=[A-Z])", "_", name))] = None if truncated else value
    return attrs


def _more_boiler(dev: ExtrasDevice, has: Callable[[str], bool]) -> list[Spec]:
    """More data points of the list, mostly gas and oil boilers (2026-12).

    Several of them are not in any PyViCare fixture, so each entity is only
    created when the property it reads is there; otherwise the feature stays
    a generic diagnostic.
    """
    feats = dev.features
    specs: list[Spec] = []

    def ok(fname: str, *props: str) -> bool:
        return has(fname) and all(p in (feats[fname].get("properties") or {}) for p in props)

    def sensor(key: str, name: str, fname: str, pname: str = "value", **kw: Any) -> Spec:
        unit = kw.pop("unit", None) or prop_unit(feats[fname], pname)
        return Spec(key=key, platform="sensor", name=name, feature=fname, value_fn=_number(pname), unit=unit, **kw)

    def binary(key: str, name: str, fname: str, value_fn: Callable[[Feature], Any] = _active, **kw: Any) -> Spec:
        return Spec(key=key, platform="binary_sensor", name=name, feature=fname, value_fn=value_fn, **kw)

    def text(key: str, name: str, fname: str, pname: str = "status", **kw: Any) -> Spec:
        return Spec(
            key=key,
            platform="sensor",
            name=name,
            feature=fname,
            value_fn=lambda f: _as_text(prop(f, pname)),
            attrs_fn=lambda f: _other_attrs(f, pname),
            **kw,
        )

    # --- device
    fname = "device.messages.logbook"
    if ok(fname, "entries"):
        specs.append(
            Spec(
                key="messages_logbook",
                platform="sensor",
                name="Logbook",
                feature=fname,
                value_fn=_count_entries,
                attrs_fn=_entries_attrs,
                state_class="measurement",
            )
        )
    if ok("device.status", "status"):
        specs.append(text("device_status", "Device status", "device.status", diagnostic=True))
    if ok("device.maintenance", "active"):
        specs.append(binary("maintenance_mode", "Maintenance mode", "device.maintenance"))
    if ok("device.messages.errors.counter.d6", "value"):
        specs.append(
            sensor("d6_errors", "D6 errors", "device.messages.errors.counter.d6",
                   state_class="total_increasing", diagnostic=True)
        )
    if ok("device.demand.external", "active"):
        specs.append(binary("external_demand", "External demand", "device.demand.external"))
    if ok("tcu.features.wirelessRemoteController", "active"):
        specs.append(
            binary("wireless_remote_controller", "Wireless remote controller",
                   "tcu.features.wirelessRemoteController", diagnostic=True)
        )

    # --- burners and flue gas
    for fname in sorted(feats):
        m = re.fullmatch(r"heating\.burners\.(\d+)\.(errorStatus|demand\.modulation|preConditions|sensors\.o2)", fname)
        if not m:
            continue
        n, kind = m[1], m[2]
        if kind == "errorStatus" and ok(fname, "status"):
            specs.append(text(f"burner_{n}_error_status", f"Burner {n} error status", fname))
        elif kind == "demand.modulation" and ok(fname, "value"):
            specs.append(
                sensor(f"burner_{n}_target_modulation", f"Burner {n} target modulation", fname,
                       unit="%", state_class="measurement")
            )
        elif kind == "preConditions" and ok(fname, "status"):
            specs.append(text(f"burner_{n}_start_preconditions", f"Burner {n} start preconditions", fname,
                              diagnostic=True))
        elif kind == "sensors.o2" and ok(fname, "value"):
            specs.append(
                sensor(f"burner_{n}_oxygen", f"Burner {n} oxygen", fname,
                       attrs_fn=_status_attrs, state_class="measurement")
            )
    for fname, key, name, extra in (
        ("heating.flue.sensors.temperature.main", "flue_gas_temperature", "Flue gas temperature",
         {"unit": "°C", "device_class": "temperature"}),
        ("heating.flue.sensors.o2.lambda", "flue_gas_oxygen", "Flue gas oxygen", {}),
        ("heating.burners.modulation.total", "burners_total_modulation", "Total burner modulation",
         {"unit": "%"}),
    ):
        if ok(fname, "value"):
            specs.append(sensor(key, name, fname, attrs_fn=_status_attrs, state_class="measurement", **extra))

    # --- efficiency of a heat pump, as its controller reports it. The core shows
    # the other values of heating.cop. "photovoltaic" replaces heating.cop.green.
    for fname, key, name in (
        ("heating.cop.photovoltaic", "cop_photovoltaic", "COP photovoltaic"),
        ("heating.seer.cooling", "seer_cooling", "SEER cooling"),
    ):
        if ok(fname, "value"):
            specs.append(sensor(key, name, fname, state_class="measurement"))
    # Whether this is the last defrosting or a total is not documented, so it has
    # no state class. The unit comes from the device: no public dump has a value.
    fname = "heating.outdoor.defrosting.thermalEnergy"
    if ok(fname, "value"):
        unit = prop_unit(feats[fname], "value")
        specs.append(
            sensor("defrosting_thermal_energy", "Defrosting thermal energy", fname,
                   device_class="energy" if unit in ("Wh", "kWh") else None)
        )
    # The core has the solar yield of the day, week, month and year, not the total.
    fname = "heating.solar.power.cumulativeProduced"
    if ok(fname, "value"):
        unit = prop_unit(feats[fname], "value")
        energy = unit in ("Wh", "kWh")
        specs.append(
            sensor("solar_yield_total", "Solar yield total", fname,
                   device_class="energy" if energy else None,
                   state_class="total_increasing" if energy else None)
        )

    # --- temperatures of the system
    for fname, key, name in (
        ("heating.boiler.sensors.temperature.commonReturn", "common_return_temperature",
         "Common return temperature"),
        ("heating.temperature.commonSupply", "common_supply_target_temperature",
         "Common supply target temperature"),
        # Return of a cascade (Viessmann: "return sum of temperature").
        ("heating.sensors.temperature.systemReturn", "system_return_temperature", "System return temperature"),
        ("heating.increasedReturn.temperature", "return_boost_target_temperature",
         "Return boost target temperature"),
        ("heating.sensors.temperature.increasedReturn", "return_boost_temperature", "Return boost temperature"),
    ):
        if ok(fname, "value"):
            specs.append(_temperature(key, name, fname, attrs_fn=_status_attrs, state_class="measurement"))

    # --- pumps
    for fname, key, name in (
        ("heating.boiler.pumps.circuit", "boiler_circuit_pump", "Boiler circuit pump"),
        ("heating.dhw.pumps.secondary", "dhw_pump_secondary", "Hot water pump secondary circuit"),
    ):
        if ok(fname, "status"):
            specs.append(binary(key, name, fname, _status_on, device_class="running"))
    for fname, key, name in (
        ("heating.configuration.internalPumpOne", "internal_pump_one_default_limit",
         "Internal pump 1 default limit"),
        ("heating.configuration.internalPumpTwo", "internal_pump_two_default_limit",
         "Internal pump 2 default limit"),
    ):
        if ok(fname, "defaultLimit"):
            specs.append(
                sensor(key, name, fname, "defaultLimit", unit="%", attrs_fn=_limit_attrs, diagnostic=True)
            )

    # --- configuration
    for p, label in (("min", "Minimum"), ("max", "Maximum")):
        fname = f"heating.configuration.flow.temperature.{p}"
        if ok(fname, "value"):
            specs.append(_temperature(f"flow_temperature_{p}", f"{label} flow temperature", fname, diagnostic=True))
    # The old feature name is deprecated in favour of heating.dhw.configuration.
    for fname in (
        "heating.dhw.configuration.temperature.dhwCylinder.max",
        "heating.configuration.dhw.temperature.dhwCylinder.max",
    ):
        if ok(fname, "value"):
            specs.append(
                _temperature("dhw_cylinder_max_temperature", "Hot water cylinder maximum temperature", fname,
                             diagnostic=True)
            )
            break

    # --- hot water cylinder
    fname = "heating.dhw.sensors.dhwCylinder.rustSurveillance.anode"
    if ok(fname, "value"):
        unit = prop_unit(feats[fname], "value")
        specs.append(
            sensor("anode_current", "Anode current", fname, attrs_fn=_status_attrs,
                   device_class="current" if unit == "mA" else None, state_class="measurement", diagnostic=True)
        )
    fname = "heating.dhw.dhwCylinder.frostprotection"
    if ok(fname, "status"):
        specs.append(binary("dhw_cylinder_frost_protection", "Hot water cylinder frost protection", fname,
                            _status_on))

    # --- per heating circuit
    for fname in sorted(feats):
        m = re.fullmatch(
            r"heating\.circuits\.(\d+)\.(zone\.mode|zone\.demand|heating\.hysteresis\.switch|"
            r"cooling\.hysteresis|"
            r"circulation\.secondaryPump|sensors\.humidity\.dewpoint|sensors\.temperature\.room|dhw\.schedule)",
            fname,
        )
        if not m:
            continue
        c, kind = m[1], m[2]
        if kind == "zone.mode" and ok(fname, "active"):
            # Viessmann: "Shows if zone is connected to heating circuit."
            specs.append(binary(f"circuit_{c}_zone_connected", f"Zone connected circuit {c}", fname,
                                device_class="connectivity"))
        elif kind == "zone.demand" and ok(fname, "active"):
            specs.append(binary(f"circuit_{c}_zone_demand", f"Zone heat demand circuit {c}", fname))
        elif kind == "heating.hysteresis.switch":
            for p, label in (("switchOnValue", "on"), ("switchOffValue", "off")):
                if ok(fname, p):
                    specs.append(
                        sensor(f"circuit_{c}_heating_hysteresis_switch_{label}",
                               f"Heating hysteresis switch-{label} circuit {c}", fname, p, unit="K",
                               diagnostic=True)
                    )
        elif kind == "cooling.hysteresis":
            for p, label in (("activationThreshold", "activation"), ("deactivationThreshold", "deactivation")):
                if ok(fname, p):
                    # The unit comes from the device: no public dump has these values.
                    specs.append(
                        sensor(f"circuit_{c}_cooling_hysteresis_{label}",
                               f"Cooling hysteresis {label} threshold circuit {c}", fname, p, diagnostic=True)
                    )
        elif kind == "circulation.secondaryPump" and ok(fname, "status"):
            specs.append(binary(f"circuit_{c}_secondary_pump", f"Secondary circulation pump circuit {c}", fname,
                                _status_on, device_class="running"))
        elif kind == "sensors.humidity.dewpoint" and ok(fname, "status"):
            specs.append(text(f"circuit_{c}_dew_point_detector", f"Dew point detector circuit {c}", fname,
                              diagnostic=True))
        elif kind == "sensors.temperature.room" and ok(fname, "status"):
            # The core shows the temperature itself, but not whether the sensor
            # is connected. No attributes: the temperature would add a row to
            # the recorder with every change.
            specs.append(
                Spec(
                    key=f"circuit_{c}_room_temperature_sensor_status",
                    platform="sensor",
                    name=f"Room temperature sensor status circuit {c}",
                    feature=fname,
                    value_fn=lambda f: _as_text(prop(f, "status")),
                    diagnostic=True,
                )
            )
        elif kind == "dhw.schedule" and ok(fname, "entries"):
            specs.append(binary(f"circuit_{c}_dhw_schedule", f"Schedule hot water circuit {c}", fname,
                                attrs_fn=_schedule_attrs))
            specs.append(
                Spec(
                    key=f"circuit_{c}_dhw_schedule_today",
                    platform="sensor",
                    name=f"Schedule hot water circuit {c} today",
                    feature=fname,
                    value_fn=_schedule_today,
                )
            )
    return specs


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _generic(dev: ExtrasDevice, handled: set[str]) -> list[Spec]:
    specs: list[Spec] = []
    for fname, feat in sorted(dev.features.items()):
        if not feat.get("isEnabled", True) or fname in handled:
            continue
        if is_covered(fname) or is_excluded(fname):
            continue
        for pname, p in (feat.get("properties") or {}).items():
            if not isinstance(p, dict):
                continue
            ptype = p.get("type")
            name = f"{fname} {pname}"
            if name in handled:
                continue  # the core has this property, not the whole feature
            key = f"x_{_slug(fname)}_{_slug(pname)}"
            if ptype == "boolean":
                specs.append(
                    Spec(
                        key=key,
                        platform="binary_sensor",
                        name=name,
                        feature=fname,
                        value_fn=(lambda f, n=pname: prop(f, n)),
                        enabled_default=False,
                        diagnostic=True,
                    )
                )
                continue
            unit = prop_unit(feat, pname)
            if ptype == "number":
                dclass = {"°C": "temperature", "bar": "pressure"}.get(unit or "")
                specs.append(
                    Spec(
                        key=key,
                        platform="sensor",
                        name=name,
                        feature=fname,
                        value_fn=_number(pname),
                        unit=unit,
                        device_class=dclass,
                        state_class="measurement" if dclass else None,
                        enabled_default=False,
                        diagnostic=True,
                    )
                )
            elif ptype in ("array", "object", "Schedule") or isinstance(
                p.get("value"), (list, dict)
            ):
                specs.append(
                    Spec(
                        key=key,
                        platform="sensor",
                        name=name,
                        feature=fname,
                        value_fn=(lambda f, n=pname: _size(prop(f, n))),
                        attrs_fn=(lambda f, n=pname: _value_attrs(prop(f, n))),
                        enabled_default=False,
                        diagnostic=True,
                    )
                )
            else:
                specs.append(
                    Spec(
                        key=key,
                        platform="sensor",
                        name=name,
                        feature=fname,
                        value_fn=(lambda f, n=pname: _as_text(prop(f, n))),
                        enabled_default=False,
                        diagnostic=True,
                    )
                )
    return specs


def _size(value: Any) -> int | None:
    return len(value) if isinstance(value, (list, dict)) else None


def _value_attrs(value: Any) -> dict[str, Any]:
    value, truncated = bounded(value)
    return {"value": value, "truncated": True} if truncated else {"value": value}


def _as_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text[:255]


GAS_UNIT = "m³"


def _gas_kwh(feature: Feature, name: str, calorific: float) -> float | None:
    """m³ x calorific value - only when the API reports the value in m³."""
    value = prop(feature, name)
    if not is_number(value) or prop_unit(feature, name) != GAS_UNIT:
        return None
    energy: float = round(value * calorific, 2)
    return energy


def _gas_energy(dev: ExtrasDevice, calorific: float | None) -> list[Spec]:
    """Gas energy in kWh = m³ x calorific value (from the gas bill).

    Note: Viessmann's own "heat production" is NOT measured - it is exactly
    gas m³ x 10 kWh/m³ (verified on a Vitodens 200, 2025 and 2026 data), so
    an efficiency ratio would always be constant. This is the real energy
    input instead.

    Only created for values the API reports in m³. Devices that already
    report gas in kWh get nothing here: the core integration shows those, and
    multiplying them would give values ~11x too high.
    """
    if not calorific:
        return []
    specs: list[Spec] = []
    for circuit, label in (("heating", "heating"), ("dhw", "hot water")):
        fname = f"heating.gas.consumption.summary.{circuit}"
        feature = dev.features.get(fname)
        if feature is None or not feature.get("isEnabled", True):
            continue
        for p, plabel, total, on in (
            ("currentDay", "today", True, True),
            ("currentMonth", "this month", True, True),
            ("lastMonth", "last month", False, False),
            ("currentYear", "this year", True, True),
            ("lastYear", "last year", False, False),
        ):
            if prop_unit(feature, p) != GAS_UNIT:
                continue
            specs.append(
                Spec(
                    key=f"gas_energy_{circuit}_{p}",
                    platform="sensor",
                    name=f"Gas energy {label} {plabel}",
                    feature=fname,
                    value_fn=(lambda f, p=p: _gas_kwh(f, p, calorific)),
                    attrs_fn=(lambda f, p=p: {"gas_m3": prop(f, p), "calorific_value": calorific}),
                    unit="kWh",
                    device_class="energy" if total else None,
                    state_class="total_increasing" if total else None,
                    enabled_default=on,
                )
            )
    return specs


_CIRCUIT_KEY = re.compile(r"circuit_(\d+)_(.+)")
_BURNER_KEY = re.compile(r"burner_(\d+)_(.+)")
_SCHEDULE_TODAY = {
    "heating_dhw_schedule_today": "schedule_today_dhw",
    "heating_dhw_pumps_circulation_schedule_today": "schedule_today_circulation",
}


def _translated(spec: Spec) -> Spec:
    """Give a curated spec its translation key; circuit numbers become a placeholder."""
    m = _CIRCUIT_KEY.fullmatch(spec.key)
    if m:
        return replace(spec, translation_key=f"circuit_{m[2].lower()}", placeholders={"circuit": m[1]})
    m = _BURNER_KEY.fullmatch(spec.key)
    if m:
        return replace(spec, translation_key=f"burner_{m[2]}", placeholders={"burner": m[1]})
    m = re.fullmatch(r"heating_circuits_(\d+)_heating_schedule_today", spec.key)
    if m:
        return replace(spec, translation_key="schedule_today_circuit", placeholders={"circuit": m[1]})
    return replace(spec, translation_key=_SCHEDULE_TODAY.get(spec.key, spec.key.lower()))


def build_specs(
    dev: ExtrasDevice, calorific: float | None = None, overlap: Overlap = NO_OVERLAP
) -> list[Spec]:
    """Return all entity specs for one device.

    Entities the core integration already provides for this device (overlap,
    see core_overlap.py) are left out, and their features are kept out of the
    generic diagnostics too.
    """
    skip, core_features = overlap
    curated = [
        _translated(s)
        for s in _curated(dev) + _gas_energy(dev, calorific)
        if s.key not in skip
    ]
    handled = (
        {s.feature for s in curated if not s.key.startswith("gas_energy_")}
        | WRITABLE_FEATURES
        | core_features
    )
    return curated + _generic(dev, handled)
