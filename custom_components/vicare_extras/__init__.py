"""ViCare Extras: the Viessmann API features the core `vicare` integration
does not expose, read from the core integration's own cache.

No login and no polling of its own - see coordinator.py for why. Writes
(commands.py) cost one API call each plus one refresh.
"""

from __future__ import annotations

import logging

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.helpers.typing import ConfigType

from .const import (
    CONF_ALLOW_RAW_COMMANDS,
    CONF_IMPORT_ELECTRICITY,
    CONF_IMPORT_GAS,
    DOMAIN,
    SUBENTRY_GAS_TARIFF,
    VICARE_DOMAIN,
)
from .coordinator import (
    ISSUE_INTERNALS,
    ISSUE_OLD_VICARE,
    ViCareExtrasConfigEntry,
    ViCareExtrasCoordinator,
    all_vicare_entries_loaded,
    arrays_store,
)
from .core_overlap import (
    ISSUE_CORE_TAKEOVER,
    async_core_keys,
    async_report_takeover,
    remove_orphaned_entities,
    takeover_targets,
    unique_ids,
)
from .entity import device_specs
from .gas_costs import Tariff, read_tariff
from .gas_diary import async_load_diary, diary_store
from .gas_sensors import gas_cost_keys
from .hygiene import hygiene_keys
from .power_check import ELECTRICITY, GAS, Family
from .programs import program_switch_keys
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.TIME,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services once; they look up the loaded entry per call."""
    async_register_services(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> bool:
    """Migrate older config entries."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        # 1.0.0 made execute_command opt-in. Existing installations keep it
        # allowed so their automations do not break; new ones start blocked.
        hass.config_entries.async_update_entry(
            entry,
            options={CONF_ALLOW_RAW_COMMANDS: True, **entry.options},
            minor_version=2,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> bool:
    coordinator = ViCareExtrasCoordinator(hass, entry)
    entry.async_on_unload(coordinator.async_unsubscribe_core)
    await coordinator.async_config_entry_first_refresh()
    if not any(dev.features for dev in coordinator.data.values()):
        # Core integration loaded but has not fetched yet - entities are
        # created from the payload, so wait for it.
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="no_data_yet")
    entry.runtime_data = coordinator
    # Weiche: values the core already provides for a device are skipped.
    coordinator.core_keys = await async_core_keys(hass)
    # Before the options and tariffs are read: a change during the setup must
    # not be missed.
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await _async_start_gas_costs(hass, entry, coordinator)
    _async_cleanup_registries(hass, entry, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    imports = ((CONF_IMPORT_ELECTRICITY, ELECTRICITY), (CONF_IMPORT_GAS, GAS))
    families = [family for option, family in imports if entry.options.get(option)]
    if coordinator.gas is not None and GAS in families:
        # Our gas statistic then comes from the diary. Never two writers.
        families.remove(GAS)
    if families:
        _async_start_statistics_import(hass, entry, coordinator, families)
    return True


def _async_start_statistics_import(
    hass: HomeAssistant,
    entry: ViCareExtrasConfigEntry,
    coordinator: ViCareExtrasCoordinator,
    families: list[Family],
) -> None:
    """Write closed days of the electricity and gas arrays after every update."""
    # Imported here: the recorder is only needed with an option enabled.
    from .statistics_import import DailyStatistics

    statistics = DailyStatistics(hass, families)

    def _run() -> None:
        entry.async_create_background_task(
            hass, statistics.async_update(coordinator.data), "vicare_extras_statistics"
        )

    entry.async_on_unload(coordinator.async_add_listener(_run))
    _run()


def gas_tariffs(entry: ViCareExtrasConfigEntry) -> list[Tariff]:
    """The gas tariffs of the entry, the oldest one first."""
    return sorted(
        (
            read_tariff(subentry.data)
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_GAS_TARIFF
        ),
        key=lambda tariff: tariff.valid_from,
    )


async def _async_start_gas_costs(
    hass: HomeAssistant, entry: ViCareExtrasConfigEntry, coordinator: ViCareExtrasCoordinator
) -> None:
    """Keep the gas diary and the costs up to date, once there was a tariff."""
    tariffs = gas_tariffs(entry)
    readable = True
    try:
        diary = await async_load_diary(hass, entry.entry_id)
    except HomeAssistantError:
        _LOGGER.exception("The gas diary cannot be read. It is left as it is, and there are no gas costs")
        diary, readable = None, False
    if not tariffs and diary is None and readable:
        return
    # Imported here: it needs the recorder.
    from .gas_tracker import GasTracker

    tracker = coordinator.gas = GasTracker(hass, entry, tariffs, diary, readable)
    if not readable:
        # The sensors stay, without a value. Nothing is written or saved.
        return

    def _run() -> None:
        entry.async_create_background_task(
            hass, tracker.async_update(coordinator.data), "vicare_extras_gas_costs"
        )

    entry.async_on_unload(tracker.async_stop)
    entry.async_on_unload(coordinator.async_add_listener(_run))
    _run()


def expected_unique_ids(coordinator: ViCareExtrasCoordinator, identifier: str) -> set[str]:
    """Every unique ID the integration creates for a device right now."""
    device = coordinator.data[identifier]
    keys = {spec.key for spec in device_specs(coordinator, device)}
    keys |= hygiene_keys(device, coordinator.overlap(identifier)[0])
    keys |= program_switch_keys(device)
    keys |= gas_cost_keys(coordinator, device)
    keys.add("api_data_from")
    return unique_ids(identifier, keys)


def _async_cleanup_registries(
    hass: HomeAssistant, entry: ViCareExtrasConfigEntry, coordinator: ViCareExtrasCoordinator
) -> None:
    """Remove entities and devices that are no longer provided.

    Entities: only for devices whose data is present right now, never because
    of an empty or failed snapshot. An entity the core took over gets a repair
    issue that hands its entity ID on to the core entity. Devices: only when
    every core ViCare entry is loaded, so a device of a temporarily failing
    entry is kept.
    """
    present = {
        identifier: expected_unique_ids(coordinator, identifier)
        for identifier, dev in coordinator.data.items()
        if dev.features
    }
    entity_registry = er.async_get(hass)
    targets: dict[str, tuple[str, str]] = {}
    for identifier in present:
        targets |= takeover_targets(entity_registry, identifier, coordinator.core_keys)
    removed = remove_orphaned_entities(hass, entry.entry_id, present)
    async_report_takeover(hass, removed, targets)

    if not all_vicare_entries_loaded(hass):
        return
    device_registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
        idents = {i for d, i in device.identifiers if d == VICARE_DOMAIN}
        if idents and not idents & set(coordinator.data):
            _LOGGER.info("ViCare device %s is gone, detaching ViCare Extras from it", device.name)
            device_registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ViCareExtrasConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing a device the core integration no longer reports."""
    coordinator = getattr(entry, "runtime_data", None)
    known = set(coordinator.data) if coordinator and coordinator.data else set()
    return not any(d == VICARE_DOMAIN and i in known for d, i in device_entry.identifiers)


async def _async_options_updated(hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_INTERNALS)
        ir.async_delete_issue(hass, DOMAIN, ISSUE_OLD_VICARE)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> None:
    """Clean up the repair issues and stored state when the integration is removed."""
    ir.async_delete_issue(hass, DOMAIN, ISSUE_INTERNALS)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_OLD_VICARE)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_CORE_TAKEOVER)
    await arrays_store(hass, entry.entry_id).async_remove()
    await diary_store(hass, entry.entry_id).async_remove()
