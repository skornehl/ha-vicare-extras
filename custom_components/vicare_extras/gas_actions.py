"""Actions for gas of months before the diary: enter them, and take them out again.

A month is entered as one number per circuit. It is kept apart from the
measured values (diary.py) and spread evenly over the days nobody measured.
The entry is reloaded afterwards, so the costs and statistics are brought up to
date by the same comparison as after every start (cost_tracker.py).
"""

from __future__ import annotations

import asyncio
from math import isfinite
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .commands import command_error, validation_error
from .const import DOMAIN
from .coordinator import ViCareExtrasConfigEntry, ViCareExtrasCoordinator
from .cost_kinds import GAS_COSTS
from .costs import HEATING, HOT_WATER, month_label
from .schedules import Features, ServiceHelpers
from .schema import vol

CONF_HEATING = "heating"
CONF_HOT_WATER = "hot_water"
CIRCUITS = {CONF_HEATING: HEATING, CONF_HOT_WATER: HOT_WATER}

MONTH = vol.All(cv.string, vol.Match(r"^20\d\d-(0[1-9]|1[0-2])$", msg="expected a month like 2021-08"))


def _gas(value: Any) -> float:
    """A quantity; "nan" and "inf" are floats too, but could not be saved."""
    number = float(cv.positive_float(value))
    if not isfinite(number):
        raise vol.Invalid("expected a number")
    return round(number, 3)


SCHEMA_IMPORT = vol.Schema(
    {
        vol.Required("months"): vol.All(
            cv.ensure_list,
            vol.Length(min=1),
            [
                vol.All(
                    {
                        vol.Required("month"): MONTH,
                        vol.Optional(CONF_HEATING): _gas,
                        vol.Optional(CONF_HOT_WATER): _gas,
                    },
                    cv.has_at_least_one_key(CONF_HEATING, CONF_HOT_WATER),
                )
            ],
        ),
        vol.Optional("dry_run", default=True): cv.boolean,
        vol.Optional("device_id"): cv.string,
    }
)
SCHEMA_REMOVE = vol.Schema(
    {
        vol.Optional("first_month"): MONTH,
        vol.Optional("last_month"): MONTH,
        vol.Optional("device_id"): cv.string,
    }
)


def read_months(entered: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """{month: {circuit: gas}}; only closed months, each one once."""
    now = month_label(dt_util.now().date())
    months: dict[str, dict[str, float]] = {}
    for item in entered:
        label = item["month"]
        if label >= now:
            raise validation_error("gas_month_not_closed", month=label)
        if label in months:
            raise validation_error("gas_month_twice", month=label)
        months[label] = {CIRCUITS[key]: item[key] for key in CIRCUITS if key in item}
    return months


# One change of entered months at a time, with its reload: two of them would
# otherwise each start from the diary as it was before the other. The settings
# page takes it, too.
_LOCK: HassKey[asyncio.Lock] = HassKey(f"{DOMAIN}_gas_months")


def months_lock(hass: HomeAssistant) -> asyncio.Lock:
    if (lock := hass.data.get(_LOCK)) is None:
        lock = hass.data[_LOCK] = asyncio.Lock()
    return lock


def still_loaded(coordinator: ViCareExtrasCoordinator) -> bool:
    """Whether the entry was not reloaded meanwhile, for example after a tariff was changed."""
    entry: ViCareExtrasConfigEntry = coordinator.config_entry
    return entry.state is ConfigEntryState.LOADED and entry.runtime_data is coordinator


def async_register_gas_services(hass: HomeAssistant, helpers: ServiceHelpers) -> None:
    """Register the actions for entered months. Admin only: they rewrite statistics."""
    lock = months_lock(hass)

    def _resolve(call: ServiceCall) -> tuple[ViCareExtrasCoordinator, str]:
        coordinator = helpers.coordinator(hass)

        def supports(features: Features) -> bool:
            return GAS_COSTS.unit(features) is not None

        identifier = helpers.resolve_target(
            hass, coordinator, supports, "heating.gas.consumption", call.data.get("device_id")
        ).identifier
        if coordinator.gas is not None and not coordinator.gas.readable:
            raise validation_error("gas_diary_unreadable")
        return coordinator, identifier

    async def import_gas_months(call: ServiceCall) -> ServiceResponse:
        # Imported here: it needs the recorder.
        from .cost_tracker import CostTracker, TrackerStopped

        months, dry_run = read_months(call.data["months"]), call.data["dry_run"]
        async with lock:
            coordinator, identifier = _resolve(call)
            tracker = coordinator.gas or CostTracker(
                hass, coordinator.config_entry, GAS_COSTS, [], None, preview=True
            )
            try:
                answer = await tracker.async_import_months(coordinator.data, identifier, months, dry_run)
            except TrackerStopped as err:
                raise command_error("gas_entry_reloaded") from err
            if answer is None:
                raise validation_error("no_current_data", device=coordinator.data[identifier].model)
            if not dry_run:
                if not still_loaded(coordinator):
                    raise command_error("gas_entry_reloaded")
                await hass.config_entries.async_reload(coordinator.config_entry.entry_id)
            return {"dry_run": dry_run, **answer}

    async def remove_imported_gas_months(call: ServiceCall) -> ServiceResponse:
        from .cost_tracker import TrackerStopped

        removed: dict[str, dict[str, float]] = {}
        async with lock:
            coordinator, identifier = _resolve(call)
            if coordinator.gas is not None:
                try:
                    removed = await coordinator.gas.async_remove_months(
                        identifier, call.data.get("first_month"), call.data.get("last_month")
                    )
                except TrackerStopped as err:
                    raise command_error("gas_entry_reloaded") from err
            if removed:
                if not still_loaded(coordinator):
                    raise command_error("gas_entry_reloaded")
                await hass.config_entries.async_reload(coordinator.config_entry.entry_id)
        shown = {circuit: key for key, circuit in CIRCUITS.items()}
        return {
            # As import_gas_months takes them, to enter them again.
            "removed": [
                {"month": label, **{shown[name]: value for name, value in values.items()}}
                for label, values in removed.items()
            ]
        }

    async_register_admin_service(
        hass,
        DOMAIN,
        "import_gas_months",
        import_gas_months,
        SCHEMA_IMPORT,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        "remove_imported_gas_months",
        remove_imported_gas_months,
        SCHEMA_REMOVE,
        supports_response=SupportsResponse.OPTIONAL,
    )
