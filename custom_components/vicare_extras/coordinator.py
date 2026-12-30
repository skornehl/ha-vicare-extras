"""Reads the core ViCare integration's PyViCare cache - no API calls.

The core `vicare` integration polls the Viessmann API (one bulk call per
gateway every 60 s x gateway count) and stores the full feature payload in
PyViCare's per-service cache. The free API tier allows ~1450 calls/day,
which the core integration already uses up almost completely, so this
integration must never fetch on its own. It only ever reads `service._cache`.

`PyViCareDevice.getProperty()` is deliberately NOT used: it re-fetches
from the API when the cache has expired.

Updates are pushed: a listener on every core coordinator re-reads the cache
right after the core fetched. The own 30 s poll of the cache is only the
fallback (for example for cores without a coordinator).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
import logging
import time
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CORE_DEFAULT_INTERVAL,
    DOMAIN,
    SCAN_INTERVAL,
    STALE_FACTOR,
    STALE_MIN,
    VICARE_DOMAIN,
)
from .core_overlap import DOCUMENTATION_URL, NO_OVERLAP, CoreKeys, Overlap, device_overlap
from .power_check import GAS, ArrayCheck

if TYPE_CHECKING:
    from .cost_tracker import CostTracker
    from .datapoint_report import DatapointReport

_LOGGER = logging.getLogger(__name__)

ISSUE_INTERNALS = "core_internals_changed"
# Several devices share one identifier: an old ViCare copy without device
# serials (issue #36), see _replaces.
ISSUE_OLD_VICARE = "old_vicare_copy"

# State of the electricity and gas array check (power_check.py); saved at most this
# often, and when Home Assistant stops.
ARRAYS_STORE_VERSION = 1
ARRAYS_SAVE_DELAY = 300


def arrays_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, ARRAYS_STORE_VERSION, f"{DOMAIN}.{entry_id}.arrays")


@dataclass
class ExtrasDevice:
    """Snapshot of one ViCare device's features.

    `features` is empty while the data is missing or stale; `cache_time` then
    still tells when the core integration fetched last.
    """

    identifier: str
    model: str
    features: dict[str, dict[str, Any]] = field(default_factory=dict)
    cache_time: datetime | None = None
    # (feature, period) -> status of an electricity or gas array, see power_check.py
    array_status: dict[tuple[str, str], str] = field(default_factory=dict)
    # Whether the gateway reports the device as online, None if it says nothing
    online: bool | None = None


class CoreInternalsChanged(Exception):
    """The core vicare integration no longer looks like we expect."""


# Objects of the core vicare integration (its ViCareDevice and coordinator)
# and of PyViCare. Their shape changes between versions, so they are read
# defensively (getattr, hasattr, AttributeError -> CoreInternalsChanged)
# and not typed further.
type CoreDevice = Any
type CoreCoordinator = Any


def vicare_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Return all loaded core ViCare config entries."""
    return [
        entry
        for entry in hass.config_entries.async_entries(VICARE_DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]


def all_vicare_entries_loaded(hass: HomeAssistant) -> bool:
    """Return True if every enabled core ViCare entry is loaded."""
    return all(
        entry.state is ConfigEntryState.LOADED
        for entry in hass.config_entries.async_entries(VICARE_DOMAIN)
        if entry.disabled_by is None
    )


def _core_devices(entry: ConfigEntry) -> list[CoreDevice]:
    try:
        return list(entry.runtime_data.devices)
    except (AttributeError, TypeError) as err:
        raise CoreInternalsChanged(f"runtime_data.devices: {err}") from err


def _device_identifier(dev: CoreDevice) -> str:
    """Mirror the core integration's device identifier (vicare/entity.py)."""
    gateway_serial: str = dev.config.getConfig().serial
    if not hasattr(dev, "serial"):
        # ViCare up to HA 2024.6 (still used by old manually installed copies,
        # issue #1) had no per-device serial and identified the device by the
        # gateway serial alone.
        return gateway_serial
    if dev.serial is not None:
        return f"{gateway_serial}_{dev.serial.replace('-', '_')}"
    return f"{gateway_serial}_{dev.config.getId()}"


def _replaces(snap: ExtrasDevice, kept: ExtrasDevice, bound_before: bool) -> bool:
    """Return True if `snap` should replace `kept`, read before with the same identifier.

    Without device serials (ViCare up to HA 2024.6) every device of a gateway
    gets the gateway serial as identifier, for example a Heatbox2 gateway
    without features and its boiler. The device with more features wins; on a
    tie (both caches empty right after a write) the core device that had the
    identifier before (`bound_before`), so writes keep going to it.
    """
    if len(snap.features) != len(kept.features):
        return len(snap.features) > len(kept.features)
    return bound_before


def _read_online(cache: Any, device_id: Any) -> bool | None:
    """Return what the gateway says about the connection of one device.

    `gateway.devices` belongs to the gateway, not to the device, so it is read
    from the whole payload. PyViCare's own `status` is not used: it is only
    fetched when the core integration starts.
    """
    features = cache.get("data") if isinstance(cache, dict) else None
    for feature in features if isinstance(features, list) else []:
        if not isinstance(feature, dict) or feature.get("feature") != "gateway.devices":
            continue
        try:
            listed = feature["properties"]["devices"]["value"]
        except (KeyError, TypeError):
            continue
        for item in listed if isinstance(listed, list) else []:
            if isinstance(item, dict) and str(item.get("id")) == str(device_id):
                return {"online": True, "offline": False}.get(str(item.get("status")).lower())
    return None


def _read_device(dev: CoreDevice) -> ExtrasDevice:
    try:
        api = dev.api
        service = api.service
        model = dev.config.getModel().replace("_", " ")
        identifier = _device_identifier(dev)
    except AttributeError as err:
        raise CoreInternalsChanged(str(err)) from err
    # PyViCare >= 2.63 keeps the accessor on the device and one cache per
    # gateway (filtered per device by _extract_entities). Older PyViCare,
    # as bundled by custom ViCare integrations, keeps it on the service and
    # one cache per device (issue #1: "'HeatPump' object has no attribute
    # 'accessor'").
    accessor = getattr(api, "accessor", None) or getattr(service, "accessor", None)

    snapshot = ExtrasDevice(identifier=identifier, model=model)
    # PyViCare <= 2.60 stores the cache as `self.__cache`, which Python
    # name-mangles to `_ViCareCachedService__cache`; `_cache` exists from 2.61.
    cache = getattr(service, "_cache", None)
    if cache is None:
        cache = getattr(service, "_ViCareCachedService__cache", None)
    if not cache:
        return snapshot
    device_id = getattr(accessor, "device_id", None)
    if device_id is None:
        try:
            device_id = dev.config.getId()
        except AttributeError:
            device_id = None
    entities = None
    if accessor is not None and hasattr(service, "_extract_entities"):
        try:
            entities = service._extract_entities(cache, accessor)  # noqa: SLF001
        except Exception:  # noqa: BLE001 - fall back to the raw payload
            entities = None
    if entities is None:
        entities = cache.get("data", []) if isinstance(cache, dict) else []
        if device_id is not None:
            entities = [
                f for f in entities
                if not isinstance(f, dict) or str(f.get("deviceId", device_id)) == str(device_id)
            ]
    # One malformed feature must not stop the others.
    snapshot.features = {
        f["feature"]: f
        for f in entities
        if isinstance(f, dict)
        and isinstance(f.get("feature"), str)
        and isinstance(f.get("properties") or {}, dict)
    }
    snapshot.cache_time = getattr(service, "_cacheTime", None) or getattr(
        service, "_ViCareCachedService__cacheTime", None
    )
    if device_id is not None:
        snapshot.online = _read_online(cache, device_id)
    return snapshot


def max_age(core_coordinator: CoreCoordinator | None) -> timedelta:
    """How old the core's data may get before it counts as stale."""
    interval = getattr(core_coordinator, "update_interval", None)
    if not isinstance(interval, timedelta):
        interval = CORE_DEFAULT_INTERVAL
    return max(interval * STALE_FACTOR, STALE_MIN)


def is_stale(cache_time: datetime | None, limit: timedelta) -> bool:
    """Return True if the fetch at `cache_time` is older than `limit`.

    PyViCare stores a naive datetime.now(); aware values are compared in
    their own zone. Unknown fetch times are not treated as stale.
    """
    if not isinstance(cache_time, datetime):
        return False
    now = datetime.now(cache_time.tzinfo) if cache_time.tzinfo else datetime.now()
    return now - cache_time > limit


def fetch_date(cache_time: datetime | None) -> date | None:
    """Local date of the core fetch.

    PyViCare stores a naive datetime.now() (the system's local time);
    astimezone() reads it as such before converting to HA's time zone.
    """
    if not isinstance(cache_time, datetime):
        return None
    return dt_util.as_local(cache_time.astimezone()).date()


def shape_of(data: dict[str, ExtrasDevice]) -> int:
    """Fingerprint of which devices, features and properties exist.

    Platforms only rebuild their entity list when this changes, so new devices
    or features get entities without a reload.
    """
    return hash(
        tuple(
            sorted(
                (
                    identifier,
                    dev.online is not None,
                    tuple(
                        sorted(
                            (
                                name,
                                bool(feat.get("isEnabled", True)),
                                tuple(sorted(feat.get("properties") or {})),
                            )
                            for name, feat in dev.features.items()
                        )
                    ),
                )
                for identifier, dev in data.items()
            )
        )
    )


class ViCareExtrasCoordinator(DataUpdateCoordinator[dict[str, ExtrasDevice]]):
    """Reads the in-memory PyViCare cache of the core integration."""

    config_entry: ViCareExtrasConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL,
        )
        # identifier -> core ViCareDevice (has .api for writes, .coordinator)
        self.core_devices: dict[str, CoreDevice] = {}
        # (platform, description key) of the loaded vicare, see core_overlap.py
        self.core_keys: CoreKeys = frozenset()
        self.shape: int | None = None
        # pending confirmation refresh per core coordinator, see commands.py
        self.confirm_tasks: dict[int | str, asyncio.Task[None]] = {}
        self._overlap: dict[str, Overlap] = {}
        self._hold_until = 0.0
        self._core_listeners: dict[int, tuple[CoreCoordinator, Callable[[], None]]] = {}
        self._stale_logged: set[str] = set()
        # What the running refresh read: devices without current data (with
        # their last fetch) and devices with current data. Logged only once
        # the refresh succeeded, see _log_availability.
        self._read_stale: dict[str, datetime | None] = {}
        self._read_current: set[str] = set()
        # identifiers already reported as shared by several devices, and the
        # devices left out as the repair issue lists them
        self._shared_logged: set[str] = set()
        self._shared_hidden = ""
        self.arrays = ArrayCheck()
        self._arrays_store = arrays_store(hass, entry.entry_id)
        self._arrays_unsaved = False
        # The cost trackers by kind of energy ("gas"): with a tariff or a diary,
        # see cost_tracker.py
        self.costs: dict[str, CostTracker] = {}
        # New data points to report, see datapoint_report.py; None if that failed
        self.datapoints: DatapointReport | None = None

    async def _async_setup(self) -> None:
        """Restore the array check, so a restart does not forget a frozen array."""
        self.arrays.load(await self._arrays_store.async_load())

    @property
    def gas(self) -> CostTracker | None:
        """The tracker of the gas costs, for the actions and the bill; None without tariff and diary."""
        return self.costs.get(GAS.name)

    # ------------------------------------------------------------ overlap
    def overlap(self, identifier: str) -> Overlap:
        """Return (skip, core features) for one device, computed once."""
        if not self.core_keys:
            return NO_OVERLAP
        if identifier not in self._overlap:
            self._overlap[identifier] = device_overlap(self.hass, self.core_keys, identifier)
        return self._overlap[identifier]

    # ------------------------------------------------------------ writes
    def hold(self, seconds: float) -> None:
        """Keep the last snapshot for `seconds` while the cache is empty.

        PyViCare clears the whole gateway cache after every write until the
        core coordinator fetches again.
        """
        self._hold_until = max(self._hold_until, time.monotonic() + seconds)

    def fresh_device(self, identifier: str) -> ExtrasDevice | None:
        """Return the device if its data is currently present."""
        dev = (self.data or {}).get(identifier)
        return dev if dev is not None and dev.features else None

    # ------------------------------------------------------------ core push
    @callback
    def _handle_core_update(self) -> None:
        self.config_entry.async_create_background_task(
            self.hass, self.async_request_refresh(), f"{DOMAIN} core update"
        )

    @callback
    def _sync_core_listeners(self, core_coordinators: list[CoreCoordinator | None]) -> None:
        current = {
            id(c): c
            for c in core_coordinators
            if c is not None and callable(getattr(c, "async_add_listener", None))
        }
        for key in [k for k in self._core_listeners if k not in current]:
            self._core_listeners.pop(key)[1]()
        for key, core in current.items():
            if key not in self._core_listeners:
                self._core_listeners[key] = (core, core.async_add_listener(self._handle_core_update))

    @callback
    def async_unsubscribe_core(self) -> None:
        """Remove the listeners from the core coordinators."""
        for _, unsub in self._core_listeners.values():
            unsub()
        self._core_listeners.clear()

    async def async_shutdown(self) -> None:
        """Stop listening to the core integration and save the array check."""
        self.async_unsubscribe_core()
        if self._arrays_unsaved:
            # Also cancels the delayed save, which would otherwise overwrite
            # what the next instance (after a reload) saves.
            self._arrays_unsaved = False
            await self._arrays_store.async_save(self.arrays.dump())
        await super().async_shutdown()

    # ------------------------------------------------------------ update
    def _settle(
        self,
        snap: ExtrasDevice,
        core: CoreCoordinator | None,
        previous: ExtrasDevice | None,
        holding: bool,
    ) -> ExtrasDevice:
        """Decide what to show for a freshly read snapshot.

        `core` is the device's core coordinator (or None for old cores).
        """
        limit = max_age(core)
        if snap.features:
            if is_stale(snap.cache_time, limit):
                self._read_stale[snap.identifier] = snap.cache_time
                return ExtrasDevice(snap.identifier, snap.model, {}, snap.cache_time)
            self._read_current.add(snap.identifier)
            return snap
        if previous is None:
            return snap
        if previous.features and (
            holding
            or (
                getattr(core, "last_update_success", True)
                and not is_stale(previous.cache_time, limit)
            )
        ):
            # The cache is empty for a moment after every write (PyViCare
            # clears it) and while the core fetches - keep the last values.
            return previous
        # Core fetch failed or nothing arrived for too long: unavailable, but
        # keep the last fetch time for the "API data from" sensor.
        self._read_stale[snap.identifier] = previous.cache_time
        return ExtrasDevice(snap.identifier, snap.model, {}, previous.cache_time)

    def _log_availability(self) -> None:
        """Log once when a device's entities go unavailable and once when they are back.

        Called after a successful refresh only, so the log matches what the
        entities show.
        """
        for identifier, cache_time in self._read_stale.items():
            if identifier not in self._stale_logged:
                self._stale_logged.add(identifier)
                _LOGGER.info(
                    "No current ViCare data for %s (last fetch %s), entities are unavailable "
                    "until the core ViCare integration fetches again",
                    identifier,
                    cache_time,
                )
        for identifier in sorted(self._read_current & self._stale_logged):
            self._stale_logged.discard(identifier)
            _LOGGER.info("ViCare data for %s is current again, entities are available", identifier)
        self._read_stale.clear()
        self._read_current.clear()

    def _report_shared(self, hidden: dict[str, list[str]], data: dict[str, ExtrasDevice]) -> None:
        """Warn once and raise a repair issue when devices share an identifier.

        `hidden` maps the identifier to the models of the devices left out.
        """
        if not hidden:
            self._shared_logged.clear()
            self._shared_hidden = ""
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_OLD_VICARE)
            return
        new = sorted(hidden.keys() - self._shared_logged)
        self._shared_logged.update(new)
        for identifier in new:
            _LOGGER.warning(
                "Several ViCare devices have the identifier %s, because the ViCare integration "
                "gives them no serial (an old copy in custom_components/vicare?). Showing %s, "
                "hiding %s. Remove custom_components/vicare and use the built-in ViCare integration",
                identifier,
                data[identifier].model,
                ", ".join(hidden[identifier]),
            )
        # Another device can win later, for example once the boiler has data.
        shown = ", ".join(model for models in hidden.values() for model in models)
        if shown == self._shared_hidden:
            return
        self._shared_hidden = shown
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_OLD_VICARE,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_OLD_VICARE,
            translation_placeholders={"hidden": shown},
            learn_more_url=f"{DOCUMENTATION_URL}/blob/main/docs/troubleshooting.md",
        )

    async def _async_update_data(self) -> dict[str, ExtrasDevice]:
        entries = vicare_entries(self.hass)
        if not entries:
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="vicare_not_loaded")
        holding = time.monotonic() < self._hold_until
        self._read_stale.clear()
        self._read_current.clear()
        old = self.data or {}
        read: dict[str, tuple[ExtrasDevice, CoreDevice]] = {}
        # identifier -> models of the devices left out, see _replaces
        hidden: dict[str, list[str]] = {}
        try:
            for vicare in entries:
                for dev in _core_devices(vicare):
                    snap = _read_device(dev)
                    if (kept := read.get(snap.identifier)) is not None:
                        bound_before = dev is self.core_devices.get(snap.identifier)
                        if _replaces(snap, kept[0], bound_before):
                            read[snap.identifier], snap = (snap, dev), kept[0]
                        # `snap` is now the device left out.
                        hidden.setdefault(snap.identifier, []).append(snap.model)
                        continue
                    read[snap.identifier] = (snap, dev)
        except CoreInternalsChanged as err:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                ISSUE_INTERNALS,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=ISSUE_INTERNALS,
                translation_placeholders={"error": str(err)},
            )
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key=ISSUE_INTERNALS,
                translation_placeholders={"error": str(err)},
            ) from err
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_INTERNALS)
        data: dict[str, ExtrasDevice] = {}
        core: dict[str, CoreDevice] = {}
        for identifier, (snap, dev) in read.items():
            core_coordinator = getattr(dev, "coordinator", None)
            settled = self._settle(snap, core_coordinator, old.get(identifier), holding)
            if (
                settled is not snap
                # None while the cache is empty, for example after a write
                and snap.cache_time is not None
                and not is_stale(snap.cache_time, max_age(core_coordinator))
            ):
                # An offline device may have no features any more. Its last
                # values are kept for a while, the connection must not be.
                settled = replace(settled, online=snap.online)
            data[identifier] = settled
            core[identifier] = dev
        self._report_shared(hidden, data)
        self._log_availability()
        for snap in data.values():
            if snap.features:
                snap.array_status = self.arrays.update(snap.identifier, snap.features)
        if self.arrays.dirty:
            self.arrays.dirty = False
            self._arrays_unsaved = True
            self._arrays_store.async_delay_save(self.arrays.dump, ARRAYS_SAVE_DELAY)
        self.core_devices = core
        self._sync_core_listeners([getattr(dev, "coordinator", None) for dev in core.values()])
        self.shape = shape_of(data)
        return data


type ViCareExtrasConfigEntry = ConfigEntry[ViCareExtrasCoordinator]
