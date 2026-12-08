"""Whether the electricity arrays of a heat pump are current (issue #28).

heating.power.consumption.{heating,dhw,total} carry `day`, `week`, `month`
and `year` arrays, newest first; index 0 is the period of the feature's
timestamp (see descriptions.POWER_PERIODS). On a Vitocal 250-A the heating
and total day arrays stopped moving on 2026-12-04 while both timestamps
stayed current: on 8 Dec index 1 still held the value of 3 Dec. The
`...ValueReadAt` properties do not tell either; they named 3 Dec already
while the arrays were still current.

Two checks per array:

- Consistent (no state): on closed periods total = heating + dhw
  (+ cooling). Every healthy diagnostics file we have adds up to the
  rounding; the frozen arrays of 8 Dec are 2.6 kWh apart for 7 Dec. The sum
  cannot tell which array is wrong, so all three are distrusted, unless one
  of them is already known to be frozen: then it says nothing about the
  others.
- Moving (state, kept across restarts): when the period of index 0 changes,
  a live array shifts by one. An array that stays exactly the same although
  a shift would have changed it is frozen until it changes again. A shift
  can leave an array unchanged only if all its closed periods are equal and
  index 0 had not passed them yet (all zeros in summer, a gas boiler's
  0.1 kWh every day); such an array is never called frozen.

The statistics import is stricter than the sensors: it only writes a day
array it has seen move on into the running day - changed at the period
change, changed after it, or its closed days changed (the shift, or a
correction). A frozen array is never written, also not right after an update
or a restart.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

POWER_PREFIX = "heating.power.consumption."
CIRCUITS = ("heating", "dhw", "total")
PERIODS = ("day", "week", "month", "year")

# Closed days seen to change in the running period: the import may write it.
OK = "ok"
# No evidence either way yet (first poll, or no change since the period began).
UNVERIFIED = "unverified"
# The period moved on, the array did not.
FROZEN = "frozen"
# total != heating + dhw on a closed period.
INCONSISTENT = "inconsistent"
UNTRUSTED = frozenset({FROZEN, INCONSISTENT})

# Allowed difference between total and the sum of its parts: Viessmann rounds
# each value to 0.1 kWh; healthy data matches exactly.
TOLERANCE_KWH = 0.2
TOLERANCE_SHARE = 0.01


def period_anchor(f: dict[str, Any]) -> date | None:
    """Local date of index 0: the date of the feature's timestamp."""
    ts = dt_util.parse_datetime(f.get("timestamp") or "")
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
    return value if isinstance(value, list) and value else None


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _cannot_have_shifted(values: list[Any]) -> bool:
    """Whether an array left unchanged by a period change proves it did not shift.

    A shift moves index 0 to index 1 and every closed period one further.
    The result equals the array before only if all closed periods are equal
    and index 0, which only grows within its period, had not passed them.
    """
    closed = values[1:]
    if any(v != closed[0] for v in closed):
        return True
    return len(values) > 1 and _number(values[0]) and _number(values[1]) and values[0] > values[1]


def _cools(features: dict[str, dict[str, Any]]) -> bool:
    """Whether the summary reports any cooling electricity."""
    f = features.get(f"{POWER_PREFIX}summary.cooling")
    if not f or not f.get("isEnabled", True):
        return False
    return any(
        isinstance(p, dict) and _number(p.get("value")) and p["value"] > 0
        for p in (f.get("properties") or {}).values()
    )


def inconsistent(features: dict[str, dict[str, Any]], period: str) -> bool:
    """Whether total differs from heating + dhw (+ cooling) on a closed period.

    False when it cannot be checked: a part is missing, or the features do
    not agree on the running period (one has not moved on after midnight yet).
    Without a cooling array, but with cooling electricity in the summary,
    total may legitimately be higher than the sum; then only a total below
    the sum counts.
    """
    arrays: dict[str, list[Any]] = {}
    labels = set()
    for circuit in ("total", "heating", "dhw", "cooling"):
        f = features.get(POWER_PREFIX + circuit)
        values = _array(f, period)
        anchor = period_anchor(f) if values is not None and f is not None else None
        if values is None or anchor is None:
            if circuit == "cooling":
                continue
            return False
        labels.add(period_label(period, anchor, 0))
        arrays[circuit] = values
    if len(labels) > 1:
        return False
    one_sided = "cooling" not in arrays and _cools(features)
    total = arrays.pop("total")
    parts = list(arrays.values())
    for i in range(1, min(len(v) for v in (total, *parts))):
        column = [total[i], *(v[i] for v in parts)]
        if not all(_number(v) for v in column):
            continue
        diff = total[i] - sum(v[i] for v in parts)
        tolerance = max(TOLERANCE_KWH, abs(total[i]) * TOLERANCE_SHARE)
        if diff < -tolerance or (diff > tolerance and not one_sided):
            return True
    return False


@dataclass
class _Seen:
    label: str  # period of index 0 at the last poll
    values: list[Any]  # the array then
    moved: str | None = None  # period it was last seen moving on into
    waiting: bool = False  # the period changed, the array has not since
    frozen: bool = False  # ... and that proves it did not shift


class ArrayCheck:
    """Status of every electricity array of every device, see module doc."""

    def __init__(self) -> None:
        self._seen: dict[str, _Seen] = {}
        # Set when the state to persist changed; the coordinator saves it.
        self.dirty = False

    def load(self, data: Any) -> None:
        """Restore the state saved by dump(); ignores anything malformed."""
        arrays = data.get("arrays") if isinstance(data, dict) else None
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
                }
                for key, s in self._seen.items()
            }
        }

    def update(self, identifier: str, features: dict[str, dict[str, Any]]) -> dict[tuple[str, str], str]:
        """Status per (feature, period) after one poll of one device."""
        status: dict[tuple[str, str], str] = {}
        for circuit in CIRCUITS:
            name = POWER_PREFIX + circuit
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
            names = [(POWER_PREFIX + c, period) for c in CIRCUITS]
            if any(status.get(n) == FROZEN for n in names) or not inconsistent(features, period):
                continue
            for n in names:
                if n in status:
                    status[n] = INCONSISTENT
        return status

    def _track(self, key: str, label: str, values: list[Any]) -> str:
        seen = self._seen.get(key)
        if seen is None:
            self._seen[key] = _Seen(label, list(values))
            self.dirty = True
            return UNVERIFIED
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
