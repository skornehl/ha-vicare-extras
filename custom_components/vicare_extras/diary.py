"""Diary: what was measured per day, month and year, kept for good.

Viessmann's lists forget a day after a week, a month after a year and a year
after one or two. The diary keeps them, so the cost of any day can be worked
out again when a price changes. It holds quantities only, never costs; the
one exception is `kept`, see Device.

Each kind of energy (cost_kinds.py) has its own, from its first tariff on
(cost_tracker.py).

The running day and month are replaced by closed values later. The last value
seen on a day is carried over as an incomplete day at midnight, until a
complete one arrives.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
import logging
from math import isfinite
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .coordinator import ExtrasDevice, fetch_date
from .cost_kinds import CostKind, Features, enabled
from .costs import (
    HEATING,
    HOT_WATER,
    LIST,
    OWN,
    RUNNING,
    SOURCES,
    TOTAL,
    Measured,
    Quantity,
    month_days,
    month_label,
)
from .descriptions import prop
from .power_check import (
    IMPLAUSIBLE,
    OK,
    PERIODS,
    TOLERANCE,
    TOLERANCE_SHARE,
    UNTRUSTED,
    UNVERIFIED,
    is_number,
    period_anchor,
    period_label,
)

_LOGGER = logging.getLogger(__name__)
# Its own list on heat pumps that cool; part of the total, see power_check.
COOLING = "cooling"

DIARY_STORE_VERSION = 1


def diary_store(hass: HomeAssistant, entry_id: str, kind: CostKind) -> Store[dict[str, Any]]:
    return Store(hass, DIARY_STORE_VERSION, f"{DOMAIN}.{entry_id}.{kind.name}_diary")


def _number(value: Any) -> float | None:
    if not is_number(value) or value < 0:
        return None
    return round(float(value), 3)


def _stored(value: Any) -> float | None:
    """A number of a saved diary, None for one that was not finite: it is stored as null."""
    number = None if value is None else float(value)
    return number if number is not None and isfinite(number) else None


def _stored_by_name(values: Mapping[str, Any]) -> dict[str, float]:
    return {str(name): number for name, value in values.items() if (number := _stored(value)) is not None}


def _stored_by_day(values: Mapping[str, Any]) -> dict[date, float]:
    return {date.fromisoformat(day): number for day, number in _stored_by_name(values).items()}


def _moved_on(values: list[tuple[int, float]], labels: list[str], stored: Mapping[str, float]) -> bool:
    """False if a list still has the values of the period before.

    Around midnight a list can arrive with the timestamp of the new day, but
    unchanged: every value then stands where the diary has its neighbour.
    """
    closed = [(i, value) for i, value in values if i > 0]
    older = [(stored[labels[i + 1]], value) for i, value in closed if labels[i + 1] in stored]
    return (
        not older
        or any(known != value for known, value in older)
        or all(stored.get(labels[i], value) == value for i, value in closed)
    )


def _adds_up(
    features: Features, prefix: str, status: Mapping[tuple[str, str], str], period: str, today: date
) -> bool:
    """Whether a running total list says the same as heating, hot water and cooling,
    value by value, in lists of `period` that are all of today."""
    if status.get((prefix + TOTAL, period)) != OK:
        return False
    parts = (HEATING, HOT_WATER, COOLING)
    found = {name: enabled(features, prefix + name) for name in (*parts, TOTAL)}
    # A list of another day would be compared a place off.
    if any(feature is not None and period_anchor(feature) != today for feature in found.values()):
        return False
    lists = {
        name: dict(Circuit._values(feature, period)) if feature is not None else {}  # noqa: SLF001
        for name, feature in found.items()
    }
    return bool(lists[TOTAL]) and all(
        abs(value - sum(lists[part].get(i, 0.0) for part in parts)) <= TOLERANCE + TOLERANCE_SHARE * value
        for i, value in lists[TOTAL].items()
    )


def _behind(values: list[tuple[int, float]], labels: list[str], stored: Mapping[str, float]) -> bool:
    """Whether a list is a day or more behind its timestamp, see CostKind.careful.

    A list that stopped keeps moving its timestamp on. After Home Assistant was
    off for two midnights, the shift by one that _moved_on looks for is not
    there either. Where the known days disagree with the list as it is, but all
    agree with it moved back by some days, it stood still.
    """

    def wrong(shift: int) -> tuple[int, int]:
        known = [(stored[labels[i + shift]], value) for i, value in values if i > 0 and labels[i + shift] in stored]
        return sum(abs(old - value) > 1e-6 for old, value in known), len(known)

    if not wrong(0)[0]:
        return False
    return any(count >= 2 and not bad for bad, count in map(wrong, range(1, len(labels) - max(i for i, _ in values))))


@dataclass
class Circuit:
    """Heating, hot water or the total of one device."""

    days: dict[date, Measured] = field(default_factory=dict)
    months: dict[str, float] = field(default_factory=dict)
    years: dict[str, float] = field(default_factory=dict)
    # Months the user entered (gas_actions.py), apart from the measured ones.
    imported: dict[str, float] = field(default_factory=dict)
    # Days of a core sensor that cannot be right, with the reason.
    rejected: dict[date, str] = field(default_factory=dict)
    # Today, and the months without a closed value: the last one seen while
    # they ran, and on which day. They change with almost every poll, so they alone are saved less often.
    running_day: tuple[date, float] | None = None
    running_months: dict[str, tuple[float, date]] = field(default_factory=dict)
    # Last value of the day before, see _read_summary.
    last_running: float | None = None
    # The value of today may be too low, see CostKind.careful.
    doubtful: bool = False
    # Past days whose value was doubtful: the list is no proof if it shows the
    # same, it may have taken it over. Only for CostKind.careful.
    doubted: dict[date, float] = field(default_factory=dict)
    # Months read from a list not seen moving on into the running month: the
    # value may belong to another month. Only for CostKind.careful.
    unsure: set[str] = field(default_factory=set)
    # The day the day list was last read, and the day it was read again after
    # days without it: what it showed then is only sure once it moved on. Only
    # for CostKind.careful.
    listed_on: date | None = None
    unchecked: date | None = None

    def set_day(self, day: date, value: Measured) -> bool:
        """Take a value if it is better than the stored one; whether anything changed."""
        if value == self.days.get(day) or not value.beats(self.days.get(day)):
            return False
        self.days[day] = value
        if value.complete:
            self.rejected.pop(day, None)
        return True

    def close(self, today: date) -> bool:
        """Carry the last value of a past day over as an incomplete day."""
        if self.running_day is None or self.running_day[0] >= today:
            return False
        day, value = self.running_day
        self.running_day, self.last_running = None, value
        if self.doubtful:
            self.doubted[day] = value
        # The lists go back 7 days.
        for old in [old for old in self.doubted if (today - old).days > 8]:
            del self.doubted[old]
        return self.set_day(day, Measured(value, RUNNING, complete=False))

    def read(
        self,
        features: Features,
        prefix: str,
        name: str,
        status: Mapping[tuple[str, str], str],
        today: date,
        careful: bool = False,
        witness: Mapping[str, bool] | None = None,
    ) -> bool:
        """Take the values of one poll; whether a closed value changed.

        `witness`: by period, whether a running total list says the same as the
        other circuits, see _adds_up.
        """
        feature = enabled(features, prefix + name)
        summary = enabled(features, f"{prefix}summary.{name}")
        changed = listed = False
        if feature is not None and period_anchor(feature) == today:
            states = {period: status.get((prefix + name, period)) for period in PERIODS}
            # A list of only 0 cannot be seen moving on. A 0 cannot vouch for
            # itself either, a list that stopped may show it: a total list that
            # agrees has to.
            live = {
                period: states[period] == OK
                or (
                    careful
                    and (witness or {}).get(period, False)
                    and states[period] == UNVERIFIED
                    and self._zeros(feature, period)
                )
                for period in PERIODS
            }
            if live["day"]:
                changed, listed = self._read_days(feature, today, careful)
            if states["month"] is not None and states["month"] not in UNTRUSTED:
                changed |= self._read_months(feature, today, careful, live["month"])
            if states["year"] is not None and states["year"] not in UNTRUSTED:
                changed |= bool(self._read_closed(feature, "year", today, self.years))
        if not listed:
            self._read_summary(summary, today)
        self.doubtful = careful and (
            not listed
            or status.get((prefix + name, "day[0]")) == IMPLAUSIBLE
            or self._overtaken(summary, today)
        )
        return changed

    def _overtaken(self, summary: dict[str, Any] | None, today: date) -> bool:
        """Whether today's summary went on while the list stood still."""
        if summary is None or period_anchor(summary) != today or self.running_day is None:
            return False
        value = _number(prop(summary, "currentDay"))
        return value is not None and value > self.running_day[1] + TOLERANCE + TOLERANCE_SHARE * value

    def _read_days(self, feature: dict[str, Any], today: date, careful: bool = False) -> tuple[bool, bool]:
        """Whether a closed day changed, and whether the list can be used."""
        values = self._values(feature, "day")
        labels = [period_label("day", today, i) for i in range(max((i for i, _ in values), default=0) + 9)]
        listed = {d.isoformat(): m.value for d, m in self.days.items() if m.source == LIST}
        if not values or not _moved_on(values, labels, listed) or (careful and _behind(values, labels, listed)):
            return False, False
        if careful:
            confirmed = {d for d, m in self.days.items() if m.source == LIST and m.complete}
            in_view = any(date.fromisoformat(labels[index]) in confirmed for index, _ in values if index > 0)
            if self.listed_on is not None and (today - self.listed_on).days > 1 and not in_view:
                # Read again after more days without it than it shows: that it
                # moved on since says little, and _behind has nothing to compare with.
                self.unchecked = today
            self.listed_on = today
        fresh = self.unchecked == today
        changed = False
        if not fresh and self.unchecked is not None:
            # It moved on as it should and shows what it showed then: that was
            # right, also the days that are out of the list by now.
            then: dict[date, Measured] = {}
            for back in range(1, len(values)):
                earlier = date.fromordinal(self.unchecked.toordinal() - back)
                known = self.days.get(earlier)
                if known is not None and known.source == LIST and not known.complete and earlier not in self.doubted:
                    then[earlier] = known
            shown = {date.fromisoformat(labels[index]): value for index, value in values if index > 0}
            both = then.keys() & shown.keys()
            if both and all(abs(then[day].value - shown[day]) <= 1e-6 for day in both):
                for earlier, known in then.items():
                    changed |= self.set_day(earlier, Measured(known.value, LIST))
            self.unchecked = None
        for index, value in values:
            day = date.fromisoformat(labels[index])
            if index == 0:
                self.running_day = (today, value)
            elif fresh and self._confirmed(day):
                # A day once sure stays as it is: a read after a gap proves nothing.
                continue
            elif value or not self._emptied(index, values, day in self.days and self.days[day].value > 0):
                # A value that was doubtful is no surer for being listed; another one is.
                sure = not fresh and self.doubted.get(day) != value
                if sure:
                    self.doubted.pop(day, None)
                changed |= self.set_day(day, Measured(value, LIST, complete=sure))
        return changed, values[0][0] == 0

    def _read_months(self, feature: dict[str, Any], today: date, careful: bool, moving: bool = True) -> bool:
        """Closed and running months.

        With `careful` a month is only proof of its days if its list is live: seen
        moving on into this month (`moving`), or its running month seen changing.
        A list that stopped shows its months a place too late. And a month that
        stood still before it was over is not taken at all.
        """
        stale = (
            {
                label: value
                for label, (value, seen) in self.running_months.items()
                if value > 0 and seen < month_days(label)[1] and not self._listed_after(seen, month_days(label)[1])
            }
            if careful
            else {}
        )
        changed = self._read_closed(feature, "month", today, self.months, stale)
        if changed is None:
            return False
        running = [value for index, value in self._values(feature, "month") if index == 0]
        live = moving
        if running:
            label, seen = period_label("month", today, 0), today
            before = self.running_months.get(label)
            if careful and before and before[0] == running[0]:
                # It may have stopped: it says nothing about the days since it last changed.
                seen = before[1]
            live |= before is not None and before[0] != running[0]
            self.running_months[label] = (running[0], seen)
        if careful:
            shown = {period_label("month", today, i) for i, _ in self._values(feature, "month") if i > 0}
            self.unsure = (self.unsure - shown) if live else (self.unsure | changed)
            self.unsure &= self.months.keys()
        # Closed; with `careful` also older than the list reaches, nothing closes
        # them any more. Gas keeps them: its days are worked out from them.
        oldest = period_label("month", today, 12) if careful else ""
        for label in [label for label in self.running_months if label in self.months or label < oldest]:
            del self.running_months[label]
        return bool(changed)

    def _confirmed(self, day: date) -> bool:
        """Whether a running list showed this day and nothing put it in doubt."""
        known = self.days.get(day)
        return known is not None and known.source == LIST and known.complete

    def _listed_after(self, seen: date, last: date) -> bool:
        """Whether a running list showed every day after `seen` up to `last`: then
        a month that stood still really ended early."""
        return all(
            (measured := self.days.get(date.fromordinal(day))) is not None
            and measured.source == LIST
            and measured.complete
            for day in range(seen.toordinal() + 1, last.toordinal() + 1)
        )

    def _read_closed(
        self,
        feature: dict[str, Any],
        period: str,
        today: date,
        stored: dict[str, float],
        stale: Mapping[str, float] | None = None,
    ) -> set[str] | None:
        """The closed values that changed; None if the list cannot be used.

        A value in `stale` is not taken: the period stood still before it ended.
        """
        values = self._values(feature, period)
        labels = [period_label(period, today, i) for i in range(max((i for i, _ in values), default=0) + 2)]
        if not values or not _moved_on(values, labels, stored):
            return None
        changed = set()
        for index, value in values:
            label = labels[index]
            if index == 0 or stored.get(label) == value or (stale or {}).get(label) == value:
                continue
            if value or not self._emptied(index, values, stored.get(label, 0) > 0):
                stored[label] = value
                changed.add(label)
        return changed

    @staticmethod
    def _emptied(index: int, values: list[tuple[int, float]], known: bool) -> bool:
        """Whether a 0 comes from a list that was reset: nothing but zeros from there on."""
        return known and not any(value for i, value in values if i > index)

    def _read_summary(self, summary: dict[str, Any] | None, today: date) -> None:
        """Today's value from the summary, while the day list cannot be used."""
        if summary is None or period_anchor(summary) != today:
            return
        value = _number(prop(summary, "currentDay"))
        if value is None:
            return
        if value and self.running_day is None:
            # After midnight it may still have the value of the day before.
            yesterday = self.days.get(date.fromordinal(today.toordinal() - 1))
            if value in (self.last_running, yesterday.value if yesterday else None):
                return
        self.running_day = (today, value)

    @classmethod
    def _zeros(cls, feature: dict[str, Any], period: str) -> bool:
        """Whether a list has values, and all of them are 0."""
        values = cls._values(feature, period)
        return bool(values) and not any(value for _, value in values)

    @staticmethod
    def _values(feature: dict[str, Any], period: str) -> list[tuple[int, float]]:
        values = prop(feature, period)
        if not isinstance(values, list):
            return []
        return [(i, number) for i, v in enumerate(values) if (number := _number(v)) is not None]

    def measured(self, today: date) -> dict[date, Measured]:
        """All days including the running one."""
        if self.running_day is None or self.running_day[0] != today:
            return self.days
        # A read after a gap is no proof of today either.
        sure = not self.doubtful and self.unchecked != today
        return {**self.days, today: Measured(self.running_day[1], RUNNING, complete=sure)}

    @property
    def own(self) -> bool:
        """Whether the device itself has values for it.

        Not if there are only months the user entered, or days from our own
        statistic, which after a lost diary may have come from such months.
        """
        return bool(
            self.months
            or self.years
            or self.running_day
            or self.running_months
            or any(measured.source != OWN for measured in self.days.values())
        )

    def __bool__(self) -> bool:
        return bool(self.days or self.imported or self.own)

    def dump(self) -> dict[str, Any]:
        return {
            "days": {d.isoformat(): [m.value, m.source, m.complete] for d, m in sorted(self.days.items())},
            "months": dict(sorted(self.months.items())),
            "years": dict(sorted(self.years.items())),
            "imported": dict(sorted(self.imported.items())),
            "rejected": {d.isoformat(): reason for d, reason in sorted(self.rejected.items())},
            "running_day": [self.running_day[0].isoformat(), self.running_day[1]] if self.running_day else None,
            "running_months": {
                label: [value, seen.isoformat()] for label, (value, seen) in sorted(self.running_months.items())
            },
            "last_running": self.last_running,
            **({"doubtful": True} if self.doubtful else {}),
            **({"doubted": {d.isoformat(): v for d, v in sorted(self.doubted.items())}} if self.doubted else {}),
            **({"unsure": sorted(self.unsure)} if self.unsure else {}),
            **({"listed_on": self.listed_on.isoformat()} if self.listed_on else {}),
            **({"unchecked": self.unchecked.isoformat()} if self.unchecked else {}),
        }

    @classmethod
    def load(cls, data: dict[str, Any]) -> Circuit:
        # A value that was not finite is left out: the rest of the diary is still right.
        running_day = data["running_day"]
        running = _stored(running_day[1]) if running_day else None
        return cls(
            days={
                # index() refuses a source it does not know.
                date.fromisoformat(day): Measured(number, SOURCES[SOURCES.index(source)], bool(complete))
                for day, (value, source, complete) in data["days"].items()
                if (number := _stored(value)) is not None
            },
            months=_stored_by_name(data["months"]),
            years=_stored_by_name(data["years"]),
            imported=_stored_by_name(data.get("imported", {})),
            rejected={date.fromisoformat(k): str(v) for k, v in data["rejected"].items()},
            running_day=(date.fromisoformat(running_day[0]), running) if running is not None else None,
            running_months={
                str(label): (number, date.fromisoformat(seen))
                for label, (value, seen) in data["running_months"].items()
                if (number := _stored(value)) is not None
            },
            last_running=_stored(data["last_running"]),
            doubtful=bool(data.get("doubtful", False)),
            doubted=_stored_by_day(data.get("doubted", {})),
            unsure={str(label) for label in data.get("unsure", [])},
            listed_on=date.fromisoformat(data["listed_on"]) if data.get("listed_on") else None,
            unchecked=date.fromisoformat(data["unchecked"]) if data.get("unchecked") else None,
        )


@dataclass
class Device:
    """Everything known about one device."""

    model: str
    unit: str
    circuits: dict[str, Circuit] = field(default_factory=dict)
    # Whether `total` counts instead of heating + hot water.
    uses_total: bool = False
    # Whether it counts for good, see CostKind.total_for_good.
    total_for_good: bool = False
    # Last day the recorder was read for this device; None: not yet.
    recorder_read: date | None = None
    # Last day the device reported any value.
    last_seen: date | None = None
    # What our statistics have of days this diary cannot know, for example
    # because it was lost: {part of the statistic: {day: cost or quantity}}. So
    # their history survives without it.
    kept: dict[str, dict[date, float]] = field(default_factory=dict)
    # Entered months that were taken out again, by circuit: only their days may
    # disappear from our daily statistic. Emptied once they are gone there.
    removed: dict[str, set[str]] = field(default_factory=dict)
    # The device changed its unit; already reported. In memory only.
    other_unit: bool = False
    # Circuits it reports right now, even if nothing could be read yet: only
    # for CostKind.careful, they are missing then. In memory only.
    reported: set[str] = field(default_factory=set, compare=False)

    def circuit(self, name: str) -> Circuit:
        return self.circuits.setdefault(name, Circuit())

    def entered_months(self) -> set[str]:
        """Months the user entered for any circuit."""
        return {label for circuit in self.circuits.values() for label in circuit.imported}

    def connected(self) -> tuple[str, str | None]:
        """First month with any use, and that month again if it is not a whole one.

        Viessmann's lists also have the months before the device was
        connected, as 0. If there are any, it was connected during the first
        month with any use, and the list only has what was used since then.
        """
        first = [label for c in self.circuits.values() for label, value in c.months.items() if value]
        first += [
            month_label(min(days))
            for c in self.circuits.values()
            if (days := [day for day, measured in c.days.items() if measured.value])
        ]
        # Without any use yet, for example after a change of the boiler in
        # summer, all of them are from before.
        used = min(first, default="9999")
        before = any(label < used for c in self.circuits.values() for label in c.months)
        return used, used if before else None

    def closed_months(self, entering: Mapping[str, Collection[str]] | None = None) -> dict[str, dict[str, float]]:
        """Viessmann's months by circuit.

        Where the user entered a month, also for the other circuit, the 0 from
        before the device was connected does not count. Of the month it was
        connected Viessmann has a part: it counts for a circuit that was not
        entered, and as the total if none was. `entering` holds months
        ({month: circuits}) that are only being checked.
        """
        first, partly = self.connected()
        entering = entering or {}
        entered = self.entered_months() | entering.keys()
        replaced = {name for name, circuit in self.circuits.items() if partly in circuit.imported}
        replaced.update(entering.get(partly or "", ()))

        def counts(name: str, label: str, value: float) -> bool:
            if label == partly:
                return not replaced if name == TOTAL else name not in replaced
            return bool(value) or label >= first or label not in entered

        return {
            name: {label: value for label, value in circuit.months.items() if counts(name, label, value)}
            for name, circuit in self.circuits.items()
        }

    def known_days(self, days: Iterable[date]) -> set[date]:
        """Days whose quantity is really known, for a bill.

        Not those before the device was connected, which Viessmann lists as 0,
        and in the month it was connected only the measured ones. Entered
        months are known, that one only if no circuit is left out.
        """
        first, partly = self.connected()
        entered = self.entered_months()
        counted = [c for name, c in self.circuits.items() if c.own and (name == TOTAL) is self.uses_total]
        if partly and not all(partly in c.imported for c in counted):
            entered.discard(partly)

        def known(day: date) -> bool:
            label = month_label(day)
            if label in entered or label > first:
                return True
            if label < first or partly is None:
                return label == first
            return all((day in c.days and c.days[day].complete) for c in counted)

        return {day for day in days if known(day)}

    def splits(self) -> bool:
        """Whether it tells heating and hot water apart: it reports one of them, or has a value of one."""
        return bool(self.reported) or any(
            (circuit := self.circuits.get(name)) is not None and bool(circuit.days or circuit.running_day)
            for name in (HEATING, HOT_WATER)
        )

    def contradictions(self) -> tuple[set[date], set[str]]:
        """Days and months where Viessmann's total is not heating + hot water.

        Some devices never add up, see power_check.py. Where `total` counts
        there is more to it, and only a lower total is wrong.
        """
        total, parts = self.circuit(TOTAL), [self.circuit(HEATING), self.circuit(HOT_WATER)]

        def wrong(whole: float, *values: float) -> bool:
            difference = whole - sum(values)
            tolerance = max(TOLERANCE, whole * TOLERANCE_SHARE)
            return difference < -tolerance or (difference > tolerance and not self.uses_total)

        listed = [{day: m.value for day, m in c.days.items() if m.source == LIST} for c in (total, *parts)]
        days = {day for day in set.intersection(*map(set, listed)) if wrong(*(values[day] for values in listed))}
        months = {
            label
            for label in total.months.keys() & parts[0].months.keys() & parts[1].months.keys()
            if wrong(*(c.months[label] for c in (total, *parts)))
        }
        return days, months

    def mark_contradictions(self, quantities: dict[str, dict[date, Quantity]]) -> None:
        """What comes from lists that contradict each other is only an estimate."""
        days, months = self.contradictions()
        if not days and not months:
            return
        for name, known in quantities.items():
            circuit = self.circuit(name)
            for day, quantity in known.items():
                measured = circuit.days.get(day)
                listed = measured is not None and measured.source == LIST
                if day in days or (not listed and month_label(day) in months):
                    known[day] = replace(quantity, estimated=True)

    def import_month(self, name: str, label: str, value: float) -> None:
        """Enter the quantity of a closed month; replaces an earlier entry."""
        self.circuit(name).imported[label] = value
        self.removed.get(name, set()).discard(label)

    def remove_month(self, name: str, label: str) -> None:
        """Take one entered month of one circuit out again."""
        if self.circuit(name).imported.pop(label, None) is not None:
            self.removed.setdefault(name, set()).add(label)

    def remove_months(self, first: str | None, last: str | None) -> dict[str, dict[str, float]]:
        """Take entered months out again; returns them as {month: {circuit: value}}."""
        out: dict[str, dict[str, float]] = {}
        for name, circuit in self.circuits.items():
            for label in sorted(circuit.imported):
                if (first is None or label >= first) and (last is None or label <= last):
                    out.setdefault(label, {})[name] = circuit.imported.pop(label)
                    self.removed.setdefault(name, set()).add(label)
        return dict(sorted(out.items()))

    def dump(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "unit": self.unit,
            "uses_total": self.uses_total,
            **({"total_for_good": True} if self.total_for_good else {}),
            "recorder_read": self.recorder_read.isoformat() if self.recorder_read else None,
            "last_seen": self.last_seen.isoformat() if self.last_seen else None,
            "circuits": {name: circuit.dump() for name, circuit in self.circuits.items()},
            "kept": {
                name: {day.isoformat(): cost for day, cost in sorted(days.items())}
                for name, days in self.kept.items()
            },
            "removed": {name: sorted(labels) for name, labels in self.removed.items() if labels},
        }

    @classmethod
    def load(cls, data: dict[str, Any], units: Collection[str]) -> Device:
        read, seen = data["recorder_read"], data["last_seen"]
        if data["unit"] not in units:
            raise ValueError(data["unit"])
        return cls(
            model=str(data["model"]),
            unit=str(data["unit"]),
            circuits={str(name): Circuit.load(c) for name, c in data["circuits"].items()},
            uses_total=bool(data["uses_total"]),
            total_for_good=bool(data.get("total_for_good", False)),
            recorder_read=date.fromisoformat(read) if read else None,
            last_seen=date.fromisoformat(seen) if seen else None,
            kept={str(name): _stored_by_day(days) for name, days in data["kept"].items()},
            removed={str(name): {str(label) for label in labels} for name, labels in data.get("removed", {}).items()},
        )


class Diary:
    """One kind of energy on all devices, see the module doc."""

    def __init__(self, kind: CostKind) -> None:
        self.kind = kind
        self.devices: dict[str, Device] = {}
        # Last factor of each bill (Bill.key), for when its days are missing
        self.factors: dict[str, float] = {}

    @classmethod
    def load(cls, data: dict[str, Any], kind: CostKind) -> Diary:
        """Restore what dump() saved.

        Raises if anything in it is not understood: a half-read diary would be
        saved over the complete one.
        """
        diary = cls(kind)
        diary.devices = {str(key): Device.load(item, kind.steps) for key, item in data["devices"].items()}
        diary.factors = _stored_by_name(data.get("factors", {}))
        return diary

    def dump(self) -> dict[str, Any]:
        return {
            "devices": {key: device.dump() for key, device in self.devices.items()},
            "factors": dict(self.factors),
        }

    def close_days(self, today: date) -> bool:
        """Carry over the running day of every circuit once it is past."""
        return any([c.close(today) for device in self.devices.values() for c in device.circuits.values()])

    def read(self, snapshot: ExtrasDevice, today: date) -> bool:
        """Take the values of one poll of one device; whether a closed value changed."""
        unit = self.kind.unit(snapshot.features)
        if unit is None or fetch_date(snapshot.cache_time) != today:
            return False
        device = self.devices.get(snapshot.identifier)
        changed = device is None
        if device is None:
            device = self.devices[snapshot.identifier] = Device(snapshot.model, unit)
        if device.unit != unit:
            if not device.other_unit:
                device.other_unit = True
                _LOGGER.warning(
                    "The %s diary of %s is in %s, but the device now reports %s. Its %s is not recorded",
                    self.kind.name,
                    snapshot.model,
                    device.unit,
                    unit,
                    self.kind.name,
                )
            return False  # m³ and kWh have no common sum
        device.other_unit = False
        if not device.total_for_good and self.kind.total_for_good(snapshot.features):
            device.total_for_good = changed = True
        uses_total = device.total_for_good or self.kind.needs_total(snapshot.features)
        if (device.model, device.uses_total, device.last_seen) != (snapshot.model, uses_total, today):
            device.model, device.uses_total, device.last_seen = snapshot.model, uses_total, today
            changed = True
        if self.kind.careful:
            device.reported = {
                name for name in (HEATING, HOT_WATER) if self.kind.reports(snapshot.features, name)
            }
        prefix = self.kind.family.prefix
        witness = {
            period: self.kind.careful and _adds_up(snapshot.features, prefix, snapshot.array_status, period, today)
            for period in PERIODS
        }
        for name in (HEATING, HOT_WATER, TOTAL):
            changed |= device.circuit(name).read(
                snapshot.features, prefix, name, snapshot.array_status, today, self.kind.careful, witness
            )
        return changed


async def async_load_diary(hass: HomeAssistant, entry_id: str, kind: CostKind) -> Diary | None:
    """The saved diary, None if there is none.

    Raises HomeAssistantError if it cannot be read, for example after going
    back from a release with a newer format; the file is left as it is.
    """
    try:
        data = await diary_store(hass, entry_id, kind).async_load()
        return None if data is None else Diary.load(data, kind)
    except (NotImplementedError, KeyError, TypeError, ValueError, AttributeError) as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key=f"{kind.name}_diary_unreadable"
        ) from err
