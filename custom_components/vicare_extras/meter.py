"""What a meter of the heat pump counted: per five minutes, split into heating and hot water.

Pure calculation, no Home Assistant. Viessmann's own electricity values come a
few times a day and sometimes days late. A meter of the heat pump in Home
Assistant (an energy sensor, or a power sensor) is exact and has a time: the
recorder keeps what it counted in every five minutes.

Each window goes to heating or hot water by what the heat pump was doing:
hot water while `heating.dhw.charging` was on, heating for the rest. Cooling
and what the device uses while it rests are therefore in heating. A window
in which that changed is split by time.

What makes a day an estimate, see the reasons below:

- the recorder has no row for some windows (Home Assistant was off). An energy
  meter counted on: what it had more afterwards is spread evenly over the
  windows without a row. A power sensor says nothing about them: lost.
- the meter went backwards: such a window counts as 0.
- nobody knows what the heat pump was doing (no data of the ViCare
  integration): that part is `unknown` and split later by Viessmann's own
  values of the day. A short gap between two equal states is no such part,
  see BRIDGED_GAP.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

WINDOW = timedelta(minutes=5)

# Config subentry `electricity_meter`: the meter of one device
CONF_DEVICE = "device"
CONF_METER = "meter"
CONF_ROD_METER = "rod_meter"
CONF_ROD_IN_METER = "rod_in_meter"
CONF_SINCE = "since"


@dataclass(frozen=True, slots=True)
class MeterConfig:
    """The meter of one device, as entered."""

    device: str
    meter: str
    since: date
    rod_meter: str | None = None
    rod_in_meter: bool = False

    @property
    def with_rod(self) -> bool:
        """Whether the costs of its days have the heating rod in them."""
        return self.rod_in_meter or self.rod_meter is not None


def read_meter(data: Mapping[str, Any]) -> MeterConfig:
    """The meter stored in one config subentry."""
    return MeterConfig(
        str(data[CONF_DEVICE]),
        str(data[CONF_METER]),
        date.fromisoformat(data[CONF_SINCE]),
        data.get(CONF_ROD_METER) or None,
        bool(data.get(CONF_ROD_IN_METER)),
    )

# Why a day is an estimate
GAP = "gap"  # windows without a row of the recorder
BACKWARDS = "backwards"  # the meter fell
NO_STATE = "no_state"  # not known whether hot water was heated
NOT_OVER = "not_over"  # for a day that is over: its last windows are still missing
NO_PRICE = "no_price"  # the price sensor had no value: the replacement price of the tariff
REASONS = (GAP, BACKWARDS, NO_STATE, NOT_OVER, NO_PRICE)

# The log of hot water charging forgets what is older.
LOG_DAYS = timedelta(days=32)
# Without a look at the device for this long, nobody knows what it did since.
LOG_STALE = timedelta(minutes=10)
# A gap up to this long counts as what was going on before it, if the same was
# going on after it: a few failed fetches do not make the day an estimate. As
# long as a state is believed without a look at the device, and less than the
# time a day is read again after midnight (SETTLED_AFTER in price_book.py).
BRIDGED_GAP = LOG_STALE


@dataclass(frozen=True, slots=True)
class Row:
    """One five-minute row of the recorder: the running sum at its end, or the average power."""

    start: datetime
    total: float | None = None  # kWh
    mean: float | None = None  # kW


def energy_windows(rows: Sequence[Row], first: datetime) -> tuple[dict[datetime, float], dict[datetime, str]]:
    """kWh of each window from `first` on, from the running sum of an energy meter.

    Returns the windows and, for those that are not measured, the reason. A
    row before `first` is the start the first window is counted from; without
    one the first row only is a start.
    """
    windows: dict[datetime, float] = {}
    reasons: dict[datetime, str] = {}
    before: Row | None = None
    for row in sorted((row for row in rows if row.total is not None), key=lambda row: row.start):
        assert row.total is not None
        if before is not None and before.total is not None and row.start >= first:
            missing = round((row.start - before.start) / WINDOW)
            grown = row.total - before.total
            reason = BACKWARDS if grown < -1e-9 else GAP if missing > 1 else None
            share = max(grown, 0.0) / max(missing, 1)
            for step in range(max(missing, 1)):
                start = row.start - step * WINDOW
                if start < first:
                    break
                windows[start] = share
                if reason is not None:
                    reasons[start] = reason
        before = row
    return dict(sorted(windows.items())), reasons


def power_windows(rows: Sequence[Row], first: datetime) -> tuple[dict[datetime, float], dict[datetime, str]]:
    """kWh of each window from `first` on, from the average power; a window without a row has none."""
    hours = WINDOW / timedelta(hours=1)
    windows = {
        row.start: max(row.mean, 0.0) * hours
        for row in sorted(rows, key=lambda row: row.start)
        if row.mean is not None and row.start >= first
    }
    return windows, {}


def _at(entry: tuple[datetime, bool | None]) -> datetime:
    return entry[0]


class ChargingLog:
    """When hot water was heated: every change of `heating.dhw.charging`, None while not known."""

    def __init__(self, entries: Sequence[tuple[datetime, bool | None]] = (), seen: datetime | None = None) -> None:
        self.entries: list[tuple[datetime, bool | None]] = sorted(entries, key=lambda entry: entry[0])
        # The last time the device was looked at
        self.seen = seen

    def note(self, now: datetime, charging: bool | None, at: datetime | None = None) -> bool:
        """Take what the device shows `now`; `at`: when the ViCare integration fetched it. Whether it is new."""
        changed = False
        if self.seen is not None and now - self.seen > LOG_STALE and self._last() is not None:
            # Nobody looked in between.
            self.entries.append((self.seen, None))
            changed = True
        self.seen = now
        if charging != self._last() or not self.entries:
            latest = self.entries[-1][0] if self.entries else None
            when = at if at is not None and at <= now and (latest is None or at > latest) else now
            if latest is not None and when <= latest:
                when = latest + timedelta(microseconds=1)
            self.entries.append((when, charging))
            changed = True
        cutoff = now - LOG_DAYS
        keep = max(bisect_right([entry[0] for entry in self.entries], cutoff) - 1, 0)
        if keep:
            del self.entries[:keep]
        return changed

    def _last(self) -> bool | None:
        return self.entries[-1][1] if self.entries else None

    def _state(self, index: int) -> bool | None:
        """What was going on from an entry to the next; a gap that is bridged has the state around it.

        The entries keep the gap as it was, so the rule also holds for a log
        that is stored already.
        """
        if index < 0:
            return None
        begin, state = self.entries[index]
        if state is None and 0 < index < len(self.entries) - 1:
            before, (end, after) = self.entries[index - 1][1], self.entries[index + 1]
            if before == after and end - begin <= BRIDGED_GAP:
                return after
        return state

    def shares(self, start: datetime, end: datetime) -> tuple[float, float, float]:
        """How much of the time from `start` to `end` was hot water, heating and not known.

        After the last look at the device (`seen`) nothing is known, but for
        the few minutes until the next one.
        """
        known_until = (self.seen + LOG_STALE) if self.seen is not None else start
        entries = self.entries
        index = bisect_right(entries, start, key=_at) - 1
        seconds = {True: 0.0, False: 0.0, None: 0.0}
        at = start
        while at < end:
            following = entries[index + 1][0] if index + 1 < len(entries) else end
            until = min(max(following, at), end)
            state = self._state(index)
            if state is not None and until > known_until:
                known = max(min(known_until, until), at)
                seconds[state] += (known - at).total_seconds()
                seconds[None] += (until - known).total_seconds()
            else:
                seconds[state] += (until - at).total_seconds()
            at = until
            index += 1
        length = (end - start).total_seconds()
        return seconds[True] / length, seconds[False] / length, seconds[None] / length


@dataclass(slots=True)
class Part:
    """Energy of one use on one day, and its cost if every window had a price."""

    kwh: float = 0.0
    cost: float | None = 0.0

    def add(self, kwh: float, price: float | None) -> None:
        self.kwh += kwh
        if kwh:
            self.cost = None if self.cost is None or price is None else self.cost + kwh * price


@dataclass(slots=True)
class MeterDay:
    """What one meter counted on one day."""

    heating: Part = field(default_factory=Part)
    hot_water: Part = field(default_factory=Part)
    # Not known whether it was heating or hot water
    unknown: Part = field(default_factory=Part)
    windows: int = 0
    reasons: set[str] = field(default_factory=set)

    @property
    def kwh(self) -> float:
        return self.heating.kwh + self.hot_water.kwh + self.unknown.kwh

    def split_cost(self, heating_share: float | None) -> tuple[float, float] | None:
        """The same for the costs; None if a window had no price."""
        costs = (self.heating.cost, self.hot_water.cost, self.unknown.cost)
        if costs[0] is None or costs[1] is None or costs[2] is None:
            return None
        share = 1.0 if heating_share is None else heating_share
        return costs[0] + costs[2] * share, costs[1] + costs[2] * (1 - share)

    def split(self, heating_share: float | None) -> tuple[float, float]:
        """Heating and hot water with the unknown part: by `heating_share`, all heating without one."""
        share = 1.0 if heating_share is None else heating_share
        return self.heating.kwh + self.unknown.kwh * share, self.hot_water.kwh + self.unknown.kwh * (1 - share)

    def dump(self) -> dict[str, Any]:
        return {
            "heating": [round(self.heating.kwh, 4), _rounded(self.heating.cost)],
            "dhw": [round(self.hot_water.kwh, 4), _rounded(self.hot_water.cost)],
            "unknown": [round(self.unknown.kwh, 4), _rounded(self.unknown.cost)],
            "windows": self.windows,
            "estimated": sorted(self.reasons),
        }

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> MeterDay:
        def part(name: str) -> Part:
            kwh, cost = data[name]
            return Part(float(kwh), None if cost is None else float(cost))

        return cls(
            part("heating"), part("dhw"), part("unknown"), int(data["windows"]), {str(r) for r in data["estimated"]}
        )


def _rounded(cost: float | None) -> float | None:
    return None if cost is None else round(cost, 5)


def meter_days(
    windows: Mapping[datetime, float],
    reasons: Mapping[datetime, str],
    log: ChargingLog,
    day_of: Callable[[datetime], date],
    price: Callable[[datetime], float | None] | None = None,
) -> dict[date, MeterDay]:
    """The windows as days; `day_of` gives the local day a window begins on.

    `price`: the price per kWh at a time, for the cost of each window at the
    price in its middle. Without it the days have no cost.
    """
    days: dict[date, MeterDay] = {}
    for start, kwh in windows.items():
        day = days.setdefault(day_of(start), MeterDay())
        day.windows += 1
        if (reason := reasons.get(start)) is not None:
            day.reasons.add(reason)
        hot_water, heating, unknown = log.shares(start, start + WINDOW)
        cost = price(start + WINDOW / 2) if price is not None else None
        day.heating.add(kwh * heating, cost)
        day.hot_water.add(kwh * hot_water, cost)
        day.unknown.add(kwh * unknown, cost)
        if unknown > 0 and kwh > 0:
            day.reasons.add(NO_STATE)
    return days


def expected_windows(start: datetime, end: datetime) -> int:
    """Windows of a day from its local midnight to the next: 288, or 276 and 300 when the clocks change."""
    # In UTC: two times of the same zone are subtracted by the clock on the wall.
    return round((end.astimezone(UTC) - start.astimezone(UTC)) / WINDOW)
