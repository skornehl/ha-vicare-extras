"""The file with what Home Assistant itself measured of electricity: prices and meters.

`.storage/vicare_extras.<entry>.electricity_meter`, next to the diary. The
diary holds Viessmann's quantities only and no costs. This file holds what
cannot be worked out again later, because the recorder forgets it after some
days: the average price of each day (price_book.py), and what a meter of the
heat pump counted with its cost at the price of the time (meter_book.py).

It only exists once a tariff takes its price from a sensor or a meter is
entered. A file that cannot be read, for example of a later release, is left
as it is: nothing is saved then.
"""

from __future__ import annotations

from collections.abc import Callable
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
SAVE_DELAY = 900
# What a part of the file can raise while it reads what is stored
UNREADABLE = (HomeAssistantError, NotImplementedError, KeyError, TypeError, ValueError, AttributeError)


def meter_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}.electricity_meter")


class ElectricityFile:
    """Loads the file once and saves the parts of those who keep something in it."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = meter_store(hass, entry_id)
        # As stored; parts nobody keeps here are saved again as they are.
        self.data: dict[str, Any] = {}
        # False if the file cannot be read: nothing is saved then.
        self.readable = True
        self._parts: dict[str, Callable[[], Any]] = {}
        self._unsaved = False
        self._save_planned = False
        # After a reload another file object has the file: this one must not save.
        self._stopped = False

    async def async_load(self) -> None:
        try:
            self.data = await self._store.async_load() or {}
        except UNREADABLE:
            self.unreadable()

    def unreadable(self) -> None:
        """Called by a part that cannot read what is stored for it, too."""
        if self.readable:
            _LOGGER.exception(
                "The stored electricity prices and meter values cannot be read. The file is left "
                "as it is; the replacement prices of the tariffs and Viessmann's values count"
            )
        self.readable = False

    def keep(self, name: str, dump: Callable[[], Any]) -> None:
        """`dump` gives what is stored under `name`."""
        self._parts[name] = dump

    def changed(self, save_soon: bool = True) -> None:
        """Something is new. Not only saved when Home Assistant stops: after a
        power cut the recorder may have forgotten the days since the last start."""
        if not self.readable or self._stopped:
            return
        self._unsaved = True
        if save_soon and not self._save_planned:
            # Asked for once: every further call would move the save further away.
            self._save_planned = True
            self._store.async_delay_save(self._dump, SAVE_DELAY)

    def _dump(self) -> dict[str, Any]:
        self._unsaved = self._save_planned = False
        return {**self.data, **{name: dump() for name, dump in self._parts.items()}}

    async def async_stop(self) -> None:
        """Save what is new, which also cancels the delayed save; after it nothing is saved any more."""
        self._stopped = True
        if self._unsaved and self.readable:
            await self._store.async_save(self._dump())
