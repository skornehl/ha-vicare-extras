"""Whether the electricity and gas arrays are current (issue #28).

heating.power.consumption.{heating,dhw,total} carry `day`, `week`, `month`
and `year` arrays, newest first; index 0 is the period of the feature's
timestamp (see descriptions.POWER_PERIODS). On a Vitocal 250-A the heating
and total day arrays stopped moving on 2026-12-04 while both timestamps
stayed current: on 8 Dec index 1 still held the value of 3 Dec. The
`...ValueReadAt` properties do not tell either; they named 3 Dec already
while the arrays were still current.

Two checks per array:

- Consistent: on closed periods total = heating + dhw (+ cooling). Dirk's
  current arrays add up to the rounding; the frozen ones of 8 Dec are
  2.6 kWh apart for 7 Dec. Some devices never add up (PyViCare's dumps of a
  Vitocal 222-S and a two-circuit Vitocal 250-A), so the check only applies
  to a device and period that added up before (remembered). The sum cannot
  tell which array is wrong, so all three are distrusted, unless one of
  them is already known to be frozen: then it says nothing about the others.
- Moving (state, kept across restarts): when the period of index 0 changes,
  a live array shifts by one. An array that stays exactly the same although
  a shift would have changed it is frozen until it changes again. A shift
  can leave an array unchanged only if all its closed periods are equal and
  index 0 had not passed them yet (all zeros in summer, a gas boiler's
  0.1 kWh every day); such an array is never called frozen.

- Rolls up (seen on Dirk's device from 4 Dec): the days of the running
  week add up to week[0], the months of the running year to year[0]. His
  heating and total month arrays stopped while the year arrays went on
  (10 Dec: Nov + Dec 365.4 kWh, year 432.2), which the shift check only
  sees at the next month change. It only applies to an array pair that
  rolled up before on this device (remembered per circuit: in PyViCare's
  two-circuit Vitocal 250-A dump heating rolls up, hot water does not). An array whose index 0 changed in the
  last 24 h, while the other one did not, is trusted; otherwise both are
  distrusted. A day array seen moving on into today (`ok`) is trusted over
  the week, so a wrong week cannot block its import. A month that moved on
  into this month is not: it may have stopped since.

The statistics import is stricter than the sensors: it only writes a day
array it has seen move on into the running day - changed at the period
change, changed after it, or its closed days changed (the shift, or a
correction). A frozen array is never written, also not right after an update
or a restart.

The running period (index 0) gets its own status under "<period>[0]", for
the diagnostics only: the sensors show closed periods, the import writes
closed days. On a Vitocal 250-A on 11 Dec all closed periods added up again,
but today's heating and total electricity stayed at 0.4 kWh while hot water
alone had 1.8 kWh and the heat pump had made 23 kWh of heat. Index 0 is
implausible when total is below heating + dhw (only where the closed periods
added up before), or when today's heat / electricity of a circuit is above
MAX_COP. It counts as ok again as soon as both fit.

Gas boilers carry the same arrays under heating.gas.consumption. (issue #49),
in m³ or kWh. The checks are the same, with what PyViCare's dumps of healthy
gas devices need (tests/fixtures/gas_arrays.json):

- Rolls up, with a margin: older boilers (kWh) read the week, month and year
  arrays about once a day, so week[0] lacks today's gas (Vitodens 200-W: days
  144 kWh, week 115). On a newer one (m³) the total month lagged behind the
  total year by today's gas. Only a coarser array that is ahead by more than
  LAG_DAYS of gas counts against the pair.
- Consistent: the total of a fuel cell device also has the gas of the fuel
  cell, which has no array in the dump of a Vitovalor PT2; then only a total
  below heating + dhw counts.
- Index 0 is not judged: the total of that newer boiler was read at 00:10 and
  stayed behind heating + dhw all morning, which would be implausible every
  day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from math import isfinite
from typing import Any, TypeGuard

from homeassistant.util import dt as dt_util

POWER_PREFIX = "heating.power.consumption."
GAS_PREFIX = "heating.gas.consumption."
FUEL_CELL_PREFIX = "heating.fuelCell."
CIRCUITS = ("heating", "dhw", "total")
PERIODS = ("day", "week", "month", "year")

# Closed days seen to change in the running period: the import may write it.
OK = "ok"
# No evidence either way yet (first poll, or no change since the period began).
UNVERIFIED = "unverified"
# The period moved on, the array did not.
FROZEN = "frozen"
# total != heating + dhw on a closed period, where it added up before.
INCONSISTENT = "inconsistent"
UNTRUSTED = frozenset({FROZEN, INCONSISTENT})
# Index 0 (the running period) cannot be right, see running_adds_up and
# running_cop_plausible.
IMPLAUSIBLE = "implausible"

# Allowed difference between total and the sum of its parts, in the unit of the
# array: Viessmann rounds each value to 0.1 kWh or m³ (older gas boilers to
# 1 kWh, where total is the sum of the rounded values); healthy data matches
# exactly.
TOLERANCE = 0.2
TOLERANCE_SHARE = 0.01

# (finer, coarser): the finer periods inside the running coarser one add up
# to index 0 of the coarser array.
ROLL_UPS = (("day", "week"), ("month", "year"))
# An array whose index 0 changed this recently counts as live.
LIVE_FOR = timedelta(hours=24)

# How far a coarser gas array may be ahead of its finer one: this many times
# the largest day in the day array.
LAG_DAYS = 2

HEAT_PREFIX = "heating.heat.production.summary."
# Today's heat / electricity of one circuit above this cannot be real ...
MAX_COP = 10
# ... once this much heat was made; right after midnight both are too small.
MIN_HEAT_KWH = 5.0


@dataclass(frozen=True)
class Family:
    """One kind of consumption: the arrays of <prefix>{heating,dhw,total}."""

    name: str  # part of the statistic IDs, see statistics_import.py
    prefix: str
    # Further part of total, next to heating and dhw.
    extra: str
    # Arrays are read at different times, see the module doc.
    lags: bool = False


ELECTRICITY = Family("electricity", POWER_PREFIX, "cooling")
GAS = Family("gas", GAS_PREFIX, "fuelCell", lags=True)
FAMILIES = (ELECTRICITY, GAS)


def _now() -> datetime:
    return dt_util.utcnow()


def period_anchor(f: dict[str, Any]) -> date | None:
    """Local date of index 0: the date of the feature's timestamp."""
    ts = _timestamp(f)
    return dt_util.as_local(ts).date() if ts else None


def period_label(period: str, anchor: date, index: int) -> str:
    """ISO name of the period at `index` (2026-12-03, 2026-W48, 2026-11, 2025).

    The names sort in time order within one kind of period.
    """
    if period == "day":
        return (anchor - timedelta(days=index)).isoformat()
    if period == "week":
        monday = anchor - timedelta(days=anchor.weekday()) - timedelta(weeks=index)
        year, week, _ = monday.isocalendar()
        return f"{year}-W{week:02d}"
    if period == "month":
        months = anchor.year * 12 + anchor.month - 1 - index
        return f"{months // 12}-{months % 12 + 1:02d}"
    return str(anchor.year - index)


def _array(f: dict[str, Any] | None, period: str) -> list[Any] | None:
    if not f or not f.get("isEnabled", True):
        return None
    p = (f.get("properties") or {}).get(period)
    value = p.get("value") if isinstance(p, dict) else None
    if not isinstance(value, list) or not value:
        return None
    # NaN is not equal to itself: the array would seem to move on every time.
    # And a whole number of more than 64 bits could not be saved.
    return [float(v) if is_number(v) else None for v in value]


def is_number(value: Any) -> TypeGuard[int | float]:
    """Whether a value from outside is a finite number.

    Python reads NaN and Infinity in JSON, Home Assistant refuses them as a
    state and stores them as null.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False  # a whole number that is no float any more


def _cannot_have_shifted(values: list[Any]) -> bool:
    """Whether an array left unchanged by a period change proves it did not shift.

    A shift moves index 0 to index 1 and every closed period one further.
    The result equals the array before only if all closed periods are equal
    and index 0, which only grows within its period, had not passed them.
    """
    closed = values[1:]
    if any(v != closed[0] for v in closed):
        return True
    return len(values) > 1 and is_number(values[0]) and is_number(values[1]) and values[0] > values[1]


def cools(features: dict[str, dict[str, Any]]) -> bool:
    """Whether the summary reports any cooling electricity."""
    f = features.get(f"{POWER_PREFIX}summary.cooling")
    if not f or not f.get("isEnabled", True):
        return False
    return any(
        isinstance(p, dict) and is_number(p.get("value")) and p["value"] > 0
        for p in (f.get("properties") or {}).values()
    )


def _has_unlisted_part(features: dict[str, dict[str, Any]], family: Family) -> bool:
    """Whether total may have a part without an array of its own."""
    if family is GAS:
        return any(
            name.startswith(FUEL_CELL_PREFIX) and f.get("isEnabled", True) for name, f in features.items()
        )
    return cools(features)


def adds_up(
    features: dict[str, dict[str, Any]], period: str, family: Family = ELECTRICITY
) -> bool | None:
    """Whether total = heating + dhw (+ cooling, + fuel cell) on the closed periods.

    None when it cannot be checked: a part is missing, the features do not
    agree on the running period (one has not moved on after midnight yet),
    or there is nothing to compare but zeros. Without a cooling array, but
    with cooling electricity in the summary, total may legitimately be
    higher than the sum; then only a total below the sum counts against it.
    The same goes for gas on a device with a fuel cell.
    """
    arrays: dict[str, list[Any]] = {}
    labels = set()
    for circuit in ("total", "heating", "dhw", family.extra):
        f = features.get(family.prefix + circuit)
        values = _array(f, period)
        anchor = period_anchor(f) if values is not None and f is not None else None
        if values is None or anchor is None:
            if circuit == family.extra:
                continue
            return None
        labels.add(period_label(period, anchor, 0))
        arrays[circuit] = values
    if len(labels) > 1:
        return None
    one_sided = family.extra not in arrays and _has_unlisted_part(features, family)
    total = arrays.pop("total")
    parts = list(arrays.values())
    compared = False
    for i in range(1, min(len(v) for v in (total, *parts))):
        column = [total[i], *(v[i] for v in parts)]
        if not all(is_number(v) for v in column):
            continue
        diff = total[i] - sum(v[i] for v in parts)
        tolerance = max(TOLERANCE, abs(total[i]) * TOLERANCE_SHARE)
        if diff < -tolerance or (diff > tolerance and not one_sided):
            return False
        compared = compared or abs(total[i]) > TOLERANCE
    return True if compared else None


def rolls_up(
    f: dict[str, Any] | None, finer: str, coarser: str, family: Family = ELECTRICITY
) -> bool | None:
    """Whether the finer periods of the running coarser one add up to it.

    None when it cannot be checked (arrays missing or too short, or nothing
    but zeros to compare), or when one array may only have been read later
    than the other (gas).
    """
    small, big = _array(f, finer), _array(f, coarser)
    anchor = period_anchor(f) if f else None
    if small is None or big is None or anchor is None:
        return None
    count = anchor.weekday() + 1 if finer == "day" else anchor.month
    part = small[:count]
    if len(part) < count or not all(is_number(v) for v in part) or not is_number(big[0]):
        return None
    if big[0] == 0 and not any(part):
        return None
    tolerance = max(TOLERANCE, 0.05 * count, abs(big[0]) * TOLERANCE_SHARE)
    ahead = big[0] - sum(part)
    if abs(ahead) <= tolerance:
        return True
    if family.lags:
        largest_day = max((v for v in _array(f, "day") or [] if is_number(v)), default=0)
        if ahead <= tolerance + LAG_DAYS * largest_day:
            return None
    return False


def _timestamp(f: dict[str, Any]) -> datetime | None:
    """The feature's timestamp in UTC; None if there is no valid one."""
    ts = f.get("timestamp")
    try:
        parsed = dt_util.parse_datetime(ts) if isinstance(ts, str) else None
        # By way of local time: period_anchor() must be able to convert it too.
        return dt_util.as_utc(dt_util.as_local(parsed)) if parsed else None
    except (ValueError, OverflowError):
        return None  # no such date, or out of range in the local time zone


def running_adds_up(features: dict[str, dict[str, Any]], period: str) -> bool | None:
    """Whether index 0 of total is at least heating + dhw (+ cooling).

    Index 0 only grows, so a total below its parts is wrong. None when it
    cannot be checked: a part is missing, the features name different
    periods, or a part is newer than total (total may not have caught up).
    """
    total_f = features.get(POWER_PREFIX + "total")
    total = _array(total_f, period)
    if total_f is None or total is None or not is_number(total[0]):
        return None
    anchor, ts = period_anchor(total_f), _timestamp(total_f)
    if anchor is None or ts is None:
        return None
    label = period_label(period, anchor, 0)
    parts = 0.0
    for circuit in ("heating", "dhw", "cooling"):
        f = features.get(POWER_PREFIX + circuit)
        values = _array(f, period)
        if f is None or values is None:
            if circuit == "cooling":
                continue
            return None
        part_anchor, part_ts = period_anchor(f), _timestamp(f)
        if part_anchor is None or period_label(period, part_anchor, 0) != label:
            return None
        if part_ts is None or part_ts > ts or not is_number(values[0]):
            return None
        parts += values[0]
    return bool(total[0] >= parts - max(TOLERANCE, parts * TOLERANCE_SHARE))


def running_cop_plausible(features: dict[str, dict[str, Any]], circuit: str) -> bool | None:
    """Whether today's heat / electricity of one circuit can be real.

    Heat from the summary (there is no heat array), electricity from the day
    array, whose index 0 this judges; the summaries can be stale on their
    own (hot water: summary 0 kWh, array 1.8 kWh). None when it cannot be
    checked: less than MIN_HEAT_KWH heat, different days, or electricity
    older than the heat (not caught up yet).
    """
    power, heat = features.get(POWER_PREFIX + circuit), features.get(HEAT_PREFIX + circuit)
    used = _array(power, "day")
    if power is None or used is None or not heat or not heat.get("isEnabled", True):
        return None
    current = (heat.get("properties") or {}).get("currentDay")
    produced = current.get("value") if isinstance(current, dict) else None
    if not is_number(produced) or produced < MIN_HEAT_KWH or not is_number(used[0]):
        return None
    power_ts, heat_ts = _timestamp(power), _timestamp(heat)
    if power_ts is None or heat_ts is None or power_ts < heat_ts:
        return None
    if period_anchor(power) != period_anchor(heat):
        return None
    return bool(used[0] * MAX_COP >= produced)


@dataclass
class _Seen:
    label: str  # period of index 0 at the last poll
    values: list[Any]  # the array then
    moved: str | None = None  # period it was last seen moving on into
    waiting: bool = False  # the period changed, the array has not since
    frozen: bool = False  # ... and that proves it did not shift
    changed_at: str | None = None  # UTC ISO time index 0 last changed


class ArrayCheck:
    """Status of every electricity and gas array of every device, see module doc."""

    def __init__(self) -> None:
        self._seen: dict[str, _Seen] = {}
        # What added up at least once: "<device>|<period>" for electricity,
        # "<device>|gas|<period>" for gas, "<device>|<feature>|<finer>><coarser>"
        # for the roll-ups.
        self._adds_up: set[str] = set()
        # Set when the state to persist changed; the coordinator saves it.
        self.dirty = False

    def load(self, data: Any) -> None:
        """Restore the state saved by dump(); ignores anything malformed."""
        if not isinstance(data, dict):
            return
        adds_up = data.get("adds_up")
        if isinstance(adds_up, list):
            self._adds_up.update(str(key) for key in adds_up)
        arrays = data.get("arrays")
        if not isinstance(arrays, dict):
            return
        for key, item in arrays.items():
            try:
                seen = _Seen(
                    label=str(item["label"]),
                    values=list(item["values"]),
                    moved=item.get("moved"),
                    waiting=bool(item.get("waiting", False)),
                    frozen=bool(item.get("frozen", False)),
                    changed_at=item.get("changed_at") if isinstance(item.get("changed_at"), str) else None,
                )
            except (KeyError, TypeError, ValueError):
                continue
            self._seen[str(key)] = seen

    def dump(self) -> dict[str, Any]:
        return {
            "arrays": {
                key: {
                    "label": s.label,
                    "values": s.values,
                    "moved": s.moved,
                    "waiting": s.waiting,
                    "frozen": s.frozen,
                    "changed_at": s.changed_at,
                }
                for key, s in self._seen.items()
            },
            "adds_up": sorted(self._adds_up),
        }

    def update(self, identifier: str, features: dict[str, dict[str, Any]]) -> dict[tuple[str, str], str]:
        """Status per (feature, period) after one poll of one device."""
        status: dict[tuple[str, str], str] = {}
        for family in FAMILIES:
            self._closed(identifier, features, status, family)
            self._roll_ups(identifier, features, status, family)
        self._running(identifier, features, status)
        return status

    def _closed(
        self,
        identifier: str,
        features: dict[str, dict[str, Any]],
        status: dict[tuple[str, str], str],
        family: Family,
    ) -> None:
        """Whether the arrays move on, and whether total is the sum of its parts."""
        for circuit in CIRCUITS:
            name = family.prefix + circuit
            f = features.get(name)
            anchor = period_anchor(f) if f else None
            if anchor is None:
                continue
            for period in PERIODS:
                values = _array(f, period)
                if values is not None:
                    key = f"{identifier}|{name}|{period}"
                    status[(name, period)] = self._track(key, period_label(period, anchor, 0), values)
        for period in PERIODS:
            names = [(family.prefix + c, period) for c in CIRCUITS]
            if any(status.get(n) == FROZEN for n in names):
                continue
            # Electricity has no family in its key: saved like this since 1.4.1.
            key = f"{identifier}|{period}" if family is ELECTRICITY else f"{identifier}|{family.name}|{period}"
            result = adds_up(features, period, family)
            if result and key not in self._adds_up:
                self._adds_up.add(key)
                self.dirty = True
            elif result is False and key in self._adds_up:
                for n in names:
                    if n in status:
                        status[n] = INCONSISTENT

    def _running(
        self, identifier: str, features: dict[str, dict[str, Any]], status: dict[tuple[str, str], str]
    ) -> None:
        """Status of index 0 of electricity under (feature, "<period>[0]"), see module doc."""
        # Gas boilers report only the auxiliary power: no COP.
        gas = any(name.startswith(GAS_PREFIX) and f.get("isEnabled", True) for name, f in features.items())
        for period in PERIODS:
            checked: set[str] = set()
            wrong: set[str] = set()
            if f"{identifier}|{period}" in self._adds_up:
                result = running_adds_up(features, period)
                if result is not None:
                    # Like the closed periods: it cannot tell which one is wrong.
                    checked.update(CIRCUITS)
                    if not result:
                        wrong.update(CIRCUITS)
            if period == "day" and not gas:
                for circuit in ("heating", "dhw"):
                    result = running_cop_plausible(features, circuit)
                    if result is not None:
                        checked.add(circuit)
                        if not result:
                            wrong.add(circuit)
            for circuit in CIRCUITS:
                name = POWER_PREFIX + circuit
                if (name, period) in status:
                    status[(name, f"{period}[0]")] = (
                        IMPLAUSIBLE if circuit in wrong else OK if circuit in checked else UNVERIFIED
                    )

    def _roll_ups(
        self,
        identifier: str,
        features: dict[str, dict[str, Any]],
        status: dict[tuple[str, str], str],
        family: Family,
    ) -> None:
        for finer, coarser in ROLL_UPS:
            for circuit in CIRCUITS:
                name = family.prefix + circuit
                if any(status.get((name, p)) == FROZEN for p in (finer, coarser)):
                    continue  # explains a mismatch, says nothing about the other
                key = f"{identifier}|{name}|{finer}>{coarser}"
                result = rolls_up(features.get(name), finer, coarser, family)
                if result and key not in self._adds_up:
                    self._adds_up.add(key)
                    self.dirty = True
                if result is not False or key not in self._adds_up:
                    continue
                # A day that moved on into today is current evidence; a month
                # that moved on into this month may have stopped since.
                ok = {p: status.get((name, p)) == OK for p in (finer, coarser)}
                if finer != "day" or ok[finer] == ok[coarser]:
                    live = {p: self._live(f"{identifier}|{name}|{p}") for p in (finer, coarser)}
                    trusted = {p: live[p] and not live[o] for p, o in ((finer, coarser), (coarser, finer))}
                else:
                    trusted = ok
                for period in (finer, coarser):
                    if not trusted[period] and (name, period) in status:
                        status[(name, period)] = INCONSISTENT

    def _live(self, key: str) -> bool:
        seen = self._seen.get(key)
        if seen is None or seen.changed_at is None:
            return False
        changed = dt_util.parse_datetime(seen.changed_at)
        return changed is not None and _now() - changed < LIVE_FOR

    def _track(self, key: str, label: str, values: list[Any]) -> str:
        seen = self._seen.get(key)
        if seen is None:
            self._seen[key] = _Seen(label, list(values))
            self.dirty = True
            return UNVERIFIED
        if values[0] != seen.values[0]:
            seen.changed_at = _now().isoformat()
        if values != seen.values:
            # Moved on: changed at the period change, after a period change
            # that left it unchanged, or its closed periods changed. A change
            # of the running value alone says nothing about the shift.
            if label > seen.label or seen.waiting or values[1:] != seen.values[1:]:
                seen.moved = label
            seen.waiting = seen.frozen = False
            seen.label, seen.values = max(label, seen.label), list(values)
            self.dirty = True
        elif label > seen.label:
            # The period changed, the array did not (yet).
            seen.waiting = True
            seen.frozen = _cannot_have_shifted(values)
            seen.label = label
            self.dirty = True
        if seen.frozen:
            return FROZEN
        return OK if seen.moved == label else UNVERIFIED
