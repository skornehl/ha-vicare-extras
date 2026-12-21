"""The price of electricity from a sensor of Home Assistant: what it was, and when.

Pure calculation, no Home Assistant. A tariff can name a sensor with the
current price per kWh (a dynamic tariff with a price for every hour or every
quarter of an hour). Its states from the recorder become a list of points in
time; from them comes the price at any moment and the average of a day.

While the sensor has no value, its last one goes on for two hours. After
that, and before its first value, the price of the tariff itself counts: its
replacement price.

Without a meter of the heat pump nobody knows at which time of a day
Viessmann's quantity was used. Its cost is then the quantity times the
average price of the day, always an estimate.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

# How long the last price goes on while the sensor has none.
HOLD = timedelta(hours=2)

# Factor from the unit of a sensor to the currency per kWh, by the part after the currency.
PER_KWH = {"kWh": 1.0, "MWh": 0.001, "Wh": 1000.0}


def unit_factor(unit: Any, currency: str) -> float | None:
    """Factor from a sensor's unit to currency per kWh; None if it is no price in the currency.

    `EUR/kWh` and `EUR/MWh`, also written with the symbol of the currency
    (`€/kWh`, `Fr./kWh`), and in hundredths of it (`ct/kWh`, `Rp./kWh`,
    `p/kWh`, `øre/kWh`).
    """
    if not isinstance(unit, str) or "/" not in unit:
        return None
    money, _, energy = unit.partition("/")
    money, per_kwh = money.strip().casefold(), PER_KWH.get(energy.strip())
    if per_kwh is None:
        return None
    if money in {currency.casefold(), *SYMBOLS.get(currency, ())}:
        return per_kwh
    if money in {*CENTS, *HUNDREDTHS.get(currency, ())}:
        return per_kwh / 100
    return None


# How a currency is written in units, next to its ISO code.
SYMBOLS: Mapping[str, tuple[str, ...]] = {
    "EUR": ("€",),
    "USD": ("$",),
    "GBP": ("£",),
    "CHF": ("fr.", "fr", "sfr.", "sfr"),
}
# A hundredth of the currency: as every currency may call it, and by its own name.
CENTS = ("ct", "ct.", "cent", "cents", "c", "¢")
HUNDREDTHS: Mapping[str, tuple[str, ...]] = {
    "EUR": ("eurocent", "c€"),
    "CHF": ("rp", "rp.", "rappen"),
    "GBP": ("p", "pence"),
    "SEK": ("öre", "ore"),
    "NOK": ("øre", "ore"),
    "DKK": ("øre", "ore"),
}


@dataclass(frozen=True, slots=True)
class PricePoint:
    """From `at` on the sensor showed `price` per kWh; None while it had no value."""

    at: datetime
    price: float | None


@dataclass(frozen=True, slots=True)
class DayPrice:
    """Average price of a day while the sensor had one, and for how much of the day that was."""

    mean: float
    share: float

    def with_replacement(self, replacement: float) -> float:
        """The average of the whole day: the replacement price counts for the rest."""
        return self.mean * self.share + replacement * (1 - self.share)


@dataclass(frozen=True, slots=True)
class Restart:
    """Home Assistant started at `at`; it had stopped at `stopped`, None if nobody knows when (a crash)."""

    at: datetime
    stopped: datetime | None = None


def _while_off(points: Sequence[PricePoint], restarts: Sequence[Restart]) -> list[PricePoint]:
    """Points without a price where Home Assistant went off: nobody saw the sensor from then on.

    Like a sensor that says it has no value, the last price goes on for HOLD
    and ends then, until the sensor shows one again. After a crash the time it
    went off is not known: the last time the sensor changed counts.
    """
    known = sorted(point.at for point in points)
    out = []
    for restart in restarts:
        stopped = restart.stopped
        if stopped is None:
            index = bisect_right(known, restart.at) - 1
            if index < 0:
                continue
            stopped = known[index]
        if stopped < restart.at:
            # A moment later than a price of that very time, so it is not dropped as older.
            out.append(PricePoint(stopped + timedelta(microseconds=1), None))
    return out


class PriceLine:
    """The price over time, from the points of one sensor."""

    def __init__(self, points: Sequence[PricePoint], restarts: Sequence[Restart] = ()) -> None:
        points = [*points, *_while_off(points, restarts)]
        # (from, price); None from where the sensor had no value for longer than HOLD.
        self._steps: list[tuple[datetime, float | None]] = []
        last: float | None = None
        for point in sorted(points, key=lambda p: p.at):
            if point.price is not None:
                last = point.price
                # A value that came back in time ends the wait for the gap.
                while self._steps and self._steps[-1][0] >= point.at:
                    self._steps.pop()
                self._steps.append((point.at, last))
            elif last is not None:
                self._steps.append((point.at + HOLD, None))
                last = None
        self._starts = [step[0] for step in self._steps]

    def at(self, when: datetime) -> float | None:
        """The price at `when`; None where the sensor has none."""
        index = bisect_right(self._starts, when) - 1
        return self._steps[index][1] if index >= 0 else None

    def mean(self, start: datetime, end: datetime) -> DayPrice | None:
        """Average from `start` to `end` over the time the sensor had a price; None without any."""
        total = covered = 0.0
        index = bisect_right(self._starts, start) - 1
        at = start
        while at < end:
            following = self._starts[index + 1] if index + 1 < len(self._starts) else end
            until = min(max(following, at), end)
            price = self._steps[index][1] if index >= 0 else None
            if price is not None:
                seconds = (until - at).total_seconds()
                total += price * seconds
                covered += seconds
            at = until
            index += 1
        if not covered:
            return None
        return DayPrice(total / covered, covered / (end - start).total_seconds())
