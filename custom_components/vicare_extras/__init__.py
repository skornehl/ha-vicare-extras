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
from homeassistant.util.hass_dict import HassKey

from .const import (
    CONF_ALLOW_RAW_COMMANDS,
    CONF_IMPORT_ELECTRICITY,
    CONF_IMPORT_GAS,
    DOMAIN,
    ISSUE_METER_UNAVAILABLE,
    SUBENTRY_ELECTRICITY_METER,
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
from .cost_kinds import COST_KINDS, ELECTRICITY_COSTS, CostKind
from .cost_sensors import cost_keys
from .costs import Tariff, read_tariff
from .datapoint_report import ISSUE_NEW_DATAPOINTS, async_start_report, datapoints_store
from .diary import async_load_diary, diary_store
from .electricity_file import ElectricityFile, meter_store
from .entity import device_specs
from .hygiene import hygiene_keys
from .meter import MeterConfig, read_meter
from .power_check import ELECTRICITY, GAS, Family
from .programs import program_switch_keys
from .services import async_register_services
from .settings_page import (
    async_hide_page,
    async_serve_page,
    async_setup_settings_page,
    async_show_page,
)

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

# Entries that load again soon, see _async_options_updated.
_RELOADING: HassKey[set[str]] = HassKey(f"{DOMAIN}_reloading")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services once; they look up the loaded entry per call."""
    async_register_services(hass)
    async_setup_settings_page(hass)
    if "frontend" in hass.config.components:
        try:
            await async_serve_page(hass)
        except Exception:  # noqa: BLE001 - ViCare Extras works without its page
            _LOGGER.exception("Could not set up the settings page")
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
    for kind in COST_KINDS:
        await _async_start_costs(hass, entry, coordinator, kind)
    _async_cleanup_registries(hass, entry, coordinator)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    imports = ((CONF_IMPORT_ELECTRICITY, ELECTRICITY), (CONF_IMPORT_GAS, GAS))
    # With a gas diary our gas statistic comes from there. Never two writers.
    taken_over = [kind.family for kind in COST_KINDS if kind.import_option and kind.name in coordinator.costs]
    families = [family for option, family in imports if entry.options.get(option) and family not in taken_over]
    if families:
        _async_start_statistics_import(hass, entry, coordinator, families)
    try:
        await async_show_page(hass, entry)
    except Exception:  # noqa: BLE001 - ViCare Extras works without its page
        _LOGGER.exception("Could not set up the settings page")
    try:
        coordinator.datapoints = await async_start_report(hass, coordinator)
    except Exception:  # noqa: BLE001 - ViCare Extras works without this report
        _LOGGER.exception("Could not look for new data points")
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


def tariffs_of(entry: ViCareExtrasConfigEntry, kind: CostKind) -> list[Tariff]:
    """The tariffs of one kind of energy, the oldest one first."""
    return sorted(
        (
            read_tariff(subentry.data)
            for subentry in entry.subentries.values()
            if subentry.subentry_type == kind.subentry_type
        ),
        key=lambda tariff: tariff.valid_from,
    )


def meters_of(entry: ViCareExtrasConfigEntry) -> list[MeterConfig]:
    """The meters of the heat pumps, one per device."""
    return [
        read_meter(subentry.data)
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_ELECTRICITY_METER
    ]


async def _async_start_costs(
    hass: HomeAssistant, entry: ViCareExtrasConfigEntry, coordinator: ViCareExtrasCoordinator, kind: CostKind
) -> None:
    """Keep the diary and the costs up to date, once there was a tariff."""
    entered = tariffs_of(entry, kind)
    entered_meters = meters_of(entry) if kind is ELECTRICITY_COSTS else []
    if kind is ELECTRICITY_COSTS and not entered_meters:
        ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_METER_UNAVAILABLE}_{entry.entry_id}")
    readable = True
    try:
        diary = await async_load_diary(hass, entry.entry_id, kind)
    except HomeAssistantError:
        _LOGGER.exception(
            "The %s diary cannot be read. It is left as it is, and there are no %s costs", kind.name, kind.name
        )
        diary, readable = None, False
    if not entered and diary is None and readable:
        return
    # Imported here: it needs the recorder.
    from .cost_tracker import CostTracker

    file = prices = meters = None
    with_price = any(tariff.price_entity is not None for tariff in entered)
    if readable and (with_price or entered_meters):
        # Imported here: they need the recorder.
        from .meter_book import MeterBook
        from .price_book import PriceBook

        file = ElectricityFile(hass, entry.entry_id)
        await file.async_load()
        prices = PriceBook(hass, file, entered) if with_price else None
        meters = MeterBook(hass, file, entered_meters, entered) if entered_meters else None
        if meters is None and file.readable and file.data.keys() & {"meters", "charging"}:
            # The last meter was removed: its days are never counted again.
            file.data = {name: part for name, part in file.data.items() if name not in ("meters", "charging")}
            file.changed()
    tracker = coordinator.costs[kind.name] = CostTracker(
        hass, entry, kind, entered, diary, readable, file=file, prices=prices, meters=meters
    )
    if not readable:
        # The sensors stay, without a value. Nothing is written or saved.
        return

    def _run() -> None:
        entry.async_create_background_task(
            hass, tracker.async_update(coordinator.data), f"vicare_extras_{kind.name}_costs"
        )

    entry.async_on_unload(tracker.async_stop)
    entry.async_on_unload(coordinator.async_add_listener(_run))
    _run()


def expected_unique_ids(coordinator: ViCareExtrasCoordinator, identifier: str) -> set[str]:
    """Every unique ID the integration creates for a device right now."""
    device = coordinator.data[identifier]
    keys = {spec.key for spec in device_specs(coordinator, device)}
    skip = coordinator.overlap(identifier)[0]
    keys |= hygiene_keys(device, skip)
    keys |= program_switch_keys(device, skip)
    keys |= cost_keys(coordinator, device)
    keys.add("api_data_from")
    if device.online is not None:
        keys.add("connection")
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
            _detach(device_registry, device, entry)


def _detach(registry: dr.DeviceRegistry, device: dr.DeviceEntry, entry: ViCareExtrasConfigEntry) -> None:
    """Take ViCare Extras off a device.

    Since Home Assistant 2026.8 a device belongs to one config entry and the
    core integration has its own, so ours is removed. Before, both share one
    device: removing it would take the core's entities with it.
    """
    if hasattr(device, "config_entry_id"):
        registry.async_remove_device(device.id)
    else:
        registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: ViCareExtrasConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Allow removing a device the core integration no longer reports."""
    coordinator = getattr(entry, "runtime_data", None)
    known = set(coordinator.data) if coordinator and coordinator.data else set()
    return not any(d == VICARE_DOMAIN and i in known for d, i in device_entry.identifiers)


async def _async_options_updated(hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> None:
    """Load again with what is stored now.

    Not right away: the settings page stores several tariffs one right after
    the other, and they load once, in the next pass of the event loop.
    """
    reloading = hass.data.setdefault(_RELOADING, set())
    if entry.entry_id in reloading:
        return
    reloading.add(entry.entry_id)

    async def _reload() -> None:
        reloading.discard(entry.entry_id)
        await hass.config_entries.async_reload(entry.entry_id)

    hass.async_create_task(_reload(), f"{DOMAIN} reload", eager_start=False)


async def async_unload_entry(hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_INTERNALS)
        ir.async_delete_issue(hass, DOMAIN, ISSUE_OLD_VICARE)
        # Back with the first look at the meters, if one is still silent.
        ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_METER_UNAVAILABLE}_{entry.entry_id}")
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ViCareExtrasConfigEntry) -> None:
    """Clean up the repair issues, the stored state and the settings page when the integration is removed."""
    async_hide_page(hass)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_INTERNALS)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_OLD_VICARE)
    ir.async_delete_issue(hass, DOMAIN, ISSUE_CORE_TAKEOVER)
    ir.async_delete_issue(hass, DOMAIN, f"{ISSUE_METER_UNAVAILABLE}_{entry.entry_id}")
    ir.async_delete_issue(hass, DOMAIN, ISSUE_NEW_DATAPOINTS)
    await datapoints_store(hass, entry.entry_id).async_remove()
    await arrays_store(hass, entry.entry_id).async_remove()
    for kind in COST_KINDS:
        await diary_store(hass, entry.entry_id, kind).async_remove()
    await meter_store(hass, entry.entry_id).async_remove()
