"""Daily electricity of heat pumps as long-term statistics (opt-in).

Viessmann keeps the electricity use of the last days in the `day` arrays of
heating.power.consumption.{heating,dhw,total}. With the option enabled, every
closed day is written as an external statistic
(`vicare_extras:<device>_electricity_<circuit>`, kWh, sum), so the Energy
dashboard has complete days even after Home Assistant was offline - as long
as the day is still in the array (7 closed days).

Each day lands in the hour starting at local midnight: daily, monthly and
yearly views are right, the hourly view shows the day as one bar.

Only days after the last imported one are added, so repeated runs never
duplicate a day. A day Viessmann corrects afterwards is not rewritten.
"""

from __future__ import annotations

from datetime import date, datetime, time
import logging
import re
from typing import Any

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import ExtrasDevice
from .descriptions import period_anchor, prop

_LOGGER = logging.getLogger(__name__)

CIRCUITS = (("heating", "heating"), ("dhw", "hot water"), ("total", "total"))


def statistic_id(identifier: str, circuit: str) -> str:
    """External statistic id; only lowercase letters, digits and _."""
    slug = re.sub(r"[^a-z0-9]+", "_", identifier.lower()).strip("_")
    return f"{DOMAIN}:{slug}_electricity_{circuit}"


def closed_days(feature: dict[str, Any]) -> list[tuple[date, float]]:
    """(date, kWh) of the closed days in the array, oldest first.

    Index 0 is the running day (date of the feature timestamp) and is left out.
    """
    anchor = period_anchor(feature)
    values = prop(feature, "day")
    if anchor is None or not isinstance(values, list):
        return []
    days = [
        (date.fromordinal(anchor.toordinal() - i), float(v))
        for i, v in enumerate(values)
        if i >= 1 and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
    ]
    return sorted(days)


def new_rows(
    days: list[tuple[date, float]], last_day: date | None, last_sum: float
) -> list[tuple[date, float, float]]:
    """(date, kWh, running sum) for the days after `last_day`."""
    rows = []
    total = last_sum
    for day, value in days:
        if last_day is not None and day <= last_day:
            continue
        total = round(total + value, 3)
        rows.append((day, value, total))
    return rows


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=dt_util.get_default_time_zone())


class ElectricityStatistics:
    """Writes closed days of all devices; remembers what is already stored."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._last: dict[str, date | None] = {}
        self._busy = False

    async def async_update(self, devices: dict[str, ExtrasDevice]) -> None:
        if self._busy:
            return
        self._busy = True
        try:
            for identifier, device in devices.items():
                for circuit, label in CIRCUITS:
                    feature = device.features.get(f"heating.power.consumption.{circuit}")
                    if feature is None or not feature.get("isEnabled", True):
                        continue
                    await self._async_write(identifier, device.model, circuit, label, feature)
        except Exception:  # noqa: BLE001 - statistics must never break the entities
            _LOGGER.exception("Could not import the electricity statistics")
        finally:
            self._busy = False

    async def _async_write(
        self, identifier: str, model: str, circuit: str, label: str, feature: dict[str, Any]
    ) -> None:
        days = closed_days(feature)
        if not days:
            return
        sid = statistic_id(identifier, circuit)
        known = self._last.get(sid)
        if sid in self._last and known is not None and days[-1][0] <= known:
            return  # nothing new since the last run, no database query
        last_day, last_sum = await self._async_last(sid)
        rows = new_rows(days, last_day, last_sum)
        self._last[sid] = rows[-1][0] if rows else last_day
        if not rows:
            return
        metadata = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=f"{model} electricity {label} (daily, Viessmann)",
            source=DOMAIN,
            statistic_id=sid,
            unit_class="energy",
            unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        )
        statistics = [
            StatisticData(start=_midnight(day), state=value, sum=total) for day, value, total in rows
        ]
        async_add_external_statistics(self.hass, metadata, statistics)
        _LOGGER.debug("Imported %s day(s) into %s", len(rows), sid)

    async def _async_last(self, sid: str) -> tuple[date | None, float]:
        result = await get_instance(self.hass).async_add_executor_job(
            get_last_statistics, self.hass, 1, sid, True, {"sum"}
        )
        rows = result.get(sid) or []
        if not rows:
            return None, 0.0
        row = rows[0]
        start = row["start"]
        start_dt = dt_util.utc_from_timestamp(start) if isinstance(start, (int, float)) else start
        return dt_util.as_local(start_dt).date(), float(row.get("sum") or 0.0)
