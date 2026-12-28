"""The settings page: served from www/, what it reads and how it stores changes.

Only for administrators. Everything is stored as the dialogs and actions store
it: the options of the entry, gas tariffs as subentries with a bill in every
tariff that takes its factor from it, electricity tariffs as subentries with a
date and a price, entered months in the gas diary. The rules are the same, too
(tariffs.py, gas_actions.py).

The page sends what was changed and the revision it has seen. If somebody else
changed it in the meantime, nothing is stored and the page has to say so. All
subentries of one change are stored without an await in between, so the entry
loads once (see __init__.py). Until the costs are worked out again `ready` is
false, and the page asks again.

The log only names what was changed: no prices, bills or quantities.

The gear of the integration opens it, and the page is in no sidebar. Home
Assistant links to the options dialog nowhere else then, so "Reconfigure" has a
switch that gives the gear back to the dialog: that form does not need the page.
ViCare Extras works without it: when the frontend is missing or something fails
here, the gear opens the dialog.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, timedelta
import hashlib
import json
import logging
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from homeassistant.components.frontend import async_remove_panel
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.panel_custom import async_register_panel
from homeassistant.components.websocket_api import async_register_command
from homeassistant.components.websocket_api.connection import ActiveConnection
from homeassistant.components.websocket_api.const import ERR_NOT_FOUND
from homeassistant.components.websocket_api.decorators import (
    async_response,
    require_admin,
    websocket_command,
)
from homeassistant.config_entries import ConfigEntry, ConfigEntryState, ConfigSubentry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import (
    CONF_ALLOW_RAW_COMMANDS,
    CONF_CALORIFIC_VALUE,
    CONF_IMPORT_ELECTRICITY,
    CONF_IMPORT_GAS,
    CONF_SEASON_START,
    CONF_SETTINGS_PAGE,
    DOMAIN,
    SEASON_STARTS,
    SUBENTRY_ELECTRICITY_METER,
    VICARE_DOMAIN,
)
from .cost_kinds import ELECTRICITY_COSTS, GAS_COSTS, CostKind
from .cost_sensors import period_label
from .costs import (
    CONF_BILL,
    CONF_BILL_FACTOR,
    CONF_BILL_FROM,
    CONF_BILL_KWH,
    CONF_BILL_TO,
    CONF_CALORIFIC,
    CONF_PRICE,
    CONF_PRICE_ENTITY,
    CONF_STANDING_CHARGE,
    CONF_VALID_FROM,
    CONF_Z_NUMBER,
    HEATING,
    HOT_WATER,
    TOTAL,
    Bill,
    month_days,
    month_label,
    read_bill,
)
from .gas_actions import CIRCUITS, SCHEMA_IMPORT, months_lock, read_months, still_loaded
from .meter import read_meter
from .months_table import read_table
from .prices import unit_factor
from .schema import vol
from .tariffs import (
    BillPlan,
    Span,
    async_check_bill,
    best_bill,
    boolean,
    check_conversion,
    check_price_entity,
    finite,
    gas_tariffs,
    gas_units,
    kind_tariffs,
    kind_units,
    metered_devices,
    plan_bill,
    ranges,
    spans,
    tariff_title,
    tariff_unique_id,
)
from .texts import read_page_texts

if TYPE_CHECKING:
    from .coordinator import ViCareExtrasCoordinator
    from .cost_tracker import CostTracker

_LOGGER = logging.getLogger(__name__)

# Somebody else changed it since the page read it.
ERR_CHANGED = "changed"
# The coordinator that was loaded when something was stored: its costs are those
# from before until the entry has loaded again, so the page is not ready.
_BEFORE: HassKey[dict[str, Any]] = HassKey(f"{DOMAIN}_page_before")

# Change it with every change of the page: a test compares it with the file. A
# browser keeps a page under its name until it loads everything again, so after
# an update only a new name brings the new page. The file takes the version from
# its address.
PAGE_VERSION = "9"
PAGE_ELEMENT = f"vicare-extras-settings-{PAGE_VERSION}"
PAGE_URL = f"/{DOMAIN}_static/vicare-extras-settings.js"
PAGE_FILE = Path(__file__).parent / "www" / "vicare-extras-settings.js"
# Not "vicare-extras": that may well be a dashboard of the user.
PAGE_PATH = "vicare-extras-settings"
# Whether the file is served, and what the gear opens since the page was
# registered: our domain, or None for the dialog.
_SERVED: HassKey[bool] = HassKey(f"{DOMAIN}_page_served")
_GEAR: HassKey[str | None] = HassKey(f"{DOMAIN}_page_gear")
# How a tariff gets from m³ to kWh on the page.
CONF_CONVERSION = "conversion"
BY_BILL, BY_CALORIFIC = "bill", "calorific"


def season_start(value: Any) -> int:
    """A month a heating season can start with; True is no month."""
    if type(value) is not int or value not in SEASON_STARTS:
        raise vol.Invalid("no such month")
    return value


OPTION_FIELDS: Mapping[str, Callable[[Any], Any]] = {
    CONF_CALORIFIC_VALUE: finite(5, 15),
    CONF_ALLOW_RAW_COMMANDS: boolean,
    CONF_IMPORT_ELECTRICITY: boolean,
    CONF_IMPORT_GAS: boolean,
    CONF_SEASON_START: season_start,
}
# Fields of a tariff; None takes an optional one out. Checked like in the dialog.
TARIFF_FIELDS: Mapping[str, Callable[[Any], Any]] = {
    CONF_VALID_FROM: lambda value: cv.date(value).isoformat(),
    CONF_PRICE: finite(),
    CONF_STANDING_CHARGE: finite(),
    CONF_CALORIFIC: finite(),
    CONF_Z_NUMBER: finite(0.5, 1.2),
    CONF_CONVERSION: vol.In([BY_BILL, BY_CALORIFIC]),
}
OPTIONAL = {CONF_STANDING_CHARGE, CONF_CALORIFIC, CONF_Z_NUMBER}
# The kinds of tariff by the name the page sends. Electricity has one price per
# kWh and nothing else, as in its dialog.
KINDS: Mapping[str, CostKind] = {kind.name: kind for kind in (GAS_COSTS, ELECTRICITY_COSTS)}
ELECTRICITY_FIELDS = (CONF_VALID_FROM, CONF_PRICE)
BILL_FIELDS: Mapping[str, Callable[[Any], Any]] = {
    CONF_BILL_KWH: finite(),
    CONF_BILL_FROM: lambda value: cv.date(value).isoformat(),
    CONF_BILL_TO: lambda value: cv.date(value).isoformat(),
}
# The circuits of a device as the page calls them
PAGE_CIRCUITS = {HEATING: "heating", HOT_WATER: "hot_water", TOTAL: "total"}
# The sensors of the costs: on the overview without the running month
SUMMARY = {
    "previous_day": ("day", False),
    "previous_month": ("month", False),
    "current_year": ("year", True),
    "previous_year": ("year", False),
}


@callback
def async_setup_settings_page(hass: HomeAssistant) -> None:
    """Register the commands of the page, once per run."""
    for command in (
        websocket_texts,
        websocket_get,
        websocket_save_options,
        websocket_save_tariff,
        websocket_delete_tariff,
        websocket_check_bill,
        websocket_save_bill,
        websocket_delete_bill,
        websocket_read_table,
        websocket_check_months,
        websocket_save_months,
    ):
        async_register_command(hass, command)


async def async_serve_page(hass: HomeAssistant) -> None:
    """Serve the file of the page, once per run."""
    if not await hass.async_add_executor_job(PAGE_FILE.is_file):
        raise FileNotFoundError(PAGE_FILE)
    await hass.http.async_register_static_paths([StaticPathConfig(PAGE_URL, str(PAGE_FILE), cache_headers=False)])
    hass.data[_SERVED] = True


async def async_show_page(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Register the page, or change what the gear opens; without a title it is in no sidebar.

    Nothing happens without a change: saving on the page loads the entry again,
    and whoever is on it must not be thrown out.
    """
    gear = DOMAIN if entry.data.get(CONF_SETTINGS_PAGE, True) else None
    if not hass.data.get(_SERVED) or (_GEAR in hass.data and hass.data[_GEAR] == gear):
        return
    async_hide_page(hass)
    await async_register_panel(
        hass,
        frontend_url_path=PAGE_PATH,
        webcomponent_name=PAGE_ELEMENT,
        module_url=f"{PAGE_URL}?v={PAGE_VERSION}",
        require_admin=True,
        config_panel_domain=gear,
    )
    hass.data[_GEAR] = gear


@callback
def async_hide_page(hass: HomeAssistant) -> None:
    """Take the page away, if it is ours."""
    if _GEAR in hass.data:
        del hass.data[_GEAR]
        async_remove_panel(hass, PAGE_PATH)


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/settings/texts", vol.Required("language"): str})
@async_response
async def websocket_texts(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the texts of the page in the language of the user."""
    connection.send_result(msg["id"], await hass.async_add_executor_job(read_page_texts, msg["language"]))


class _Refused(Exception):
    """Nothing is stored, and the page has to read again."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class _Wrong(Exception):
    """What was sent cannot be stored; the page shows it at the field."""

    def __init__(self, setting: str, error: str, placeholders: Mapping[str, str] | None = None) -> None:
        super().__init__(error)
        self.answer = {"saved": False, "errors": [{"setting": setting, "error": error, "placeholders": dict(placeholders or {})}]}


def _entry(hass: HomeAssistant) -> ConfigEntry:
    entries = hass.config_entries.async_entries(DOMAIN, include_ignore=False)
    if not entries:
        raise _Refused(ERR_NOT_FOUND, "ViCare Extras is not set up")
    return entries[0]


def _loaded(entry: ConfigEntry) -> ViCareExtrasCoordinator:
    if entry.state is not ConfigEntryState.LOADED:
        raise _Wrong("base", "entry_not_loaded")
    coordinator: ViCareExtrasCoordinator = entry.runtime_data
    return coordinator


def _revision(shown: Any) -> str:
    return hashlib.sha256(json.dumps(shown, sort_keys=True, default=str).encode()).hexdigest()


def _shown_options(entry: ConfigEntry) -> dict[str, Any]:
    options = entry.options
    return {
        CONF_CALORIFIC_VALUE: options.get(CONF_CALORIFIC_VALUE),
        **{key: bool(options.get(key, False)) for key in (CONF_ALLOW_RAW_COMMANDS, CONF_IMPORT_ELECTRICITY, CONF_IMPORT_GAS)},
        # Only when chosen: without it everything is as before there was one.
        **({CONF_SEASON_START: options[CONF_SEASON_START]} if CONF_SEASON_START in options else {}),
    }


def _tariffs_revision(entry: ConfigEntry, kind: CostKind = GAS_COSTS) -> str:
    return _revision([[t.subentry_id, dict(t.data)] for t in kind_tariffs(entry, kind)])


def _months_revision(tracker: CostTracker | None, identifier: str) -> str:
    device = tracker.diary.devices.get(identifier) if tracker else None
    return _revision({name: c.imported for name, c in device.circuits.items()} if device else {})


def _check(seen: Any, now: str, what: str) -> None:
    if seen != now:
        raise _Refused(ERR_CHANGED, f"The {what} changed in the meantime")


def _send(connection: ActiveConnection, msg: dict[str, Any], work: Callable[[], dict[str, Any]]) -> None:
    try:
        connection.send_result(msg["id"], work())
    except _Wrong as wrong:
        connection.send_result(msg["id"], wrong.answer)
    except _Refused as err:
        connection.send_error(msg["id"], err.code, str(err))


async def _async_send(connection: ActiveConnection, msg: dict[str, Any], work: Any) -> None:
    try:
        connection.send_result(msg["id"], await work)
    except _Wrong as wrong:
        connection.send_result(msg["id"], wrong.answer)
    except _Refused as err:
        connection.send_error(msg["id"], err.code, str(err))


# ---------------------------------------------------------------- reading


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/settings/get"})
@callback
def websocket_get(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Send the settings, the tariffs and bills, and what the costs say about them."""
    _send(connection, msg, lambda: answer(hass, _entry(hass)))


def answer(hass: HomeAssistant, entry: ConfigEntry, *, stored: bool = False) -> dict[str, Any]:
    """What the page shows. Right after storing, the entry loads again: not ready yet."""
    coordinator = entry.runtime_data if entry.state is ConfigEntryState.LOADED else None
    trackers = list(coordinator.costs.values()) if coordinator is not None else []
    before = hass.data.get(_BEFORE, {})
    if before.get(entry.entry_id) is not None and before[entry.entry_id] is not coordinator and coordinator is not None:
        del before[entry.entry_id]  # loaded again
    # An unreadable diary never works anything out: there is nothing to wait for.
    worked_out = entry.entry_id not in before and all(not tracker.readable or tracker.ready for tracker in trackers)
    return {
        # A page of another version says that it is one.
        "page_version": PAGE_VERSION,
        "entry_id": entry.entry_id,
        # Not loaded: ViCare Extras is not running, the page cannot change much.
        "loaded": coordinator is not None,
        "ready": not stored and coordinator is not None and worked_out,
        "revision": _revision(_shown_options(entry)),
        "options": _shown_options(entry),
        "currency": hass.config.currency,
        "gas": _gas(hass, entry, coordinator) if coordinator is not None else None,
        "electricity": _electricity(hass, entry, coordinator) if coordinator is not None else None,
    }


def _gas(hass: HomeAssistant, entry: ConfigEntry, coordinator: ViCareExtrasCoordinator) -> dict[str, Any] | None:
    units, subentries, tracker = gas_units(coordinator), gas_tariffs(entry), coordinator.gas
    if not units and not subentries:
        return None
    # The day the costs were worked out for, as the sensors use it.
    today = tracker.today if tracker else dt_util.now().date()
    known = spans(subentries, today)
    applied = {t.valid_from: t.factor for t in tracker.current_tariffs} if tracker else {}
    tariffs = []
    for i, (subentry, span) in enumerate(zip(subentries, known, strict=True)):
        missing = _missing(tracker, span.first, span.last, today) if tracker and span.first < today else []
        tariffs.append(
            {
                "id": subentry.subentry_id,
                "revision": _revision(dict(subentry.data)),
                "data": dict(subentry.data),
                "until": span.last.isoformat() if i + 1 < len(known) else None,
                "factor": applied.get(span.first),
                "bill": span.bill.key if span.bill else None,
                "missing": missing,
                **_costs(tracker, span.first, span.last),
            }
        )
    return {
        "units": sorted(units),
        "readable": tracker.readable if tracker else True,
        "revision": _tariffs_revision(entry),
        "tariffs": tariffs,
        "bills": _bills(tracker, subentries, known, applied, today),
        "devices": _devices(hass, entry, tracker, today) if tracker else [],
    }


def _electricity(hass: HomeAssistant, entry: ConfigEntry, coordinator: ViCareExtrasCoordinator) -> dict[str, Any] | None:
    """Like gas, without bills and entered months. Its missing days have nothing
    to enter: the costs of each device say which they are."""
    kind = ELECTRICITY_COSTS
    units, subentries, tracker = kind_units(coordinator, kind), kind_tariffs(entry, kind), coordinator.costs.get(kind.name)
    if not units and not subentries:
        return None
    today = tracker.today if tracker else dt_util.now().date()
    known = spans(subentries, today)
    names = {identifier: (d.name_by_user or d.name) for identifier, d in _registered(hass, entry).items()}
    metered = metered_devices(entry)
    return {
        "units": sorted(units),
        "readable": tracker.readable if tracker else True,
        # Devices without gas: without an electricity tariff they have no costs at all.
        "without_gas": sorted(
            names.get(identifier) or device.model
            for identifier, device in coordinator.data.items()
            if (kind.unit(device.features) or identifier in metered)
            and not GAS_COSTS.unit(device.features)
        ),
        "revision": _tariffs_revision(entry, kind),
        "tariffs": [
            {
                "id": subentry.subentry_id,
                "revision": _revision(dict(subentry.data)),
                "data": dict(subentry.data),
                "until": span.last.isoformat() if i + 1 < len(known) else None,
                **_costs(tracker, span.first, span.last),
            }
            for i, (subentry, span) in enumerate(zip(subentries, known, strict=True))
        ],
        "devices": _devices(hass, entry, tracker, today, months=False) if tracker else [],
        "price_sensors": _price_sensors(hass, subentries),
        "meters": [
            {
                "device": names.get(meter.device) or subentry.title,
                "meter": _sensor_name(hass, meter.meter),
                "rod_meter": _sensor_name(hass, meter.rod_meter) if meter.rod_meter else None,
                "rod_in_meter": meter.rod_in_meter,
                "since": meter.since.isoformat(),
            }
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_ELECTRICITY_METER and (meter := read_meter(subentry.data))
        ],
    }


def _sensor_name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    return str(state.name) if state is not None else entity_id


def _price_sensors(hass: HomeAssistant, subentries: list[ConfigSubentry]) -> list[dict[str, str]]:
    """The sensors a tariff can take its price from, and those the tariffs name."""
    found = {
        state.entity_id
        for state in hass.states.async_all("sensor")
        if unit_factor(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT), hass.config.currency) is not None
    }
    found |= {sensor for subentry in subentries if (sensor := subentry.data.get(CONF_PRICE_ENTITY))}
    return sorted(
        ({"id": entity_id, "name": _sensor_name(hass, entity_id)} for entity_id in found),
        key=lambda sensor: (sensor["name"].lower(), sensor["id"]),
    )


def _missing(tracker: CostTracker, first: date, last: date, today: date) -> list[list[str]]:
    """Runs of days without gas, as the bill check finds them."""
    check = tracker.check_bill(Bill(0.0, first, min(last, today - timedelta(days=1))))
    return [[a.isoformat(), b.isoformat()] for a, b in ranges(check.missing)]


def _costs(tracker: CostTracker | None, first: date, last: date) -> dict[str, Any]:
    """Cost of a tariff so far, all devices together, from the days the sensors use."""
    if tracker is None:
        return {"cost": None, "days": 0, "estimated_days": 0}
    low, high = first.isoformat(), last.isoformat()
    days = [(label, p) for periods in tracker.periods.values() for label, p in periods.day.items() if low <= label <= high]
    return {
        "cost": round(sum(p.cost for _, p in days), 2) if days else None,
        "days": len({label for label, _ in days}),
        "estimated_days": len({label for label, p in days if p.estimated_days}),
    }


def _bills(
    tracker: CostTracker | None,
    subentries: list[ConfigSubentry],
    known: list[Span],
    applied: Mapping[date, float | None],
    today: date,
) -> list[dict[str, Any]]:
    """Every bill once, with the tariffs that use it and whether it still gives a factor.

    `if_deleted` says what its tariffs take instead, for the question before deleting.
    """
    bills: dict[str, dict[str, Any]] = {}
    for subentry, span in zip(subentries, known, strict=True):
        if span.bill is None:
            continue
        stored = subentry.data[CONF_BILL]
        item = bills.setdefault(
            span.bill.key,
            {
                "key": span.bill.key,
                **{k: stored[k] for k in (CONF_BILL_KWH, CONF_BILL_FROM, CONF_BILL_TO)},
                # The one that applies: worked out, or the last one it had.
                "factor": applied.get(span.first, stored.get(CONF_BILL_FACTOR)),
                "tariffs": [],
            },
        )
        item["tariffs"].append(subentry.subentry_id)
        if "if_deleted" not in item:
            plan = plan_bill(known, None, span.bill)
            item["if_deleted"] = {
                "others": [
                    {"tariff": begins.first.isoformat(), "from": bill.first.isoformat(), "to": bill.last.isoformat()}
                    for begins in known
                    if (bill := plan.changed.get(begins.id)) is not None
                ],
                "refused": [begins.first.isoformat() for begins in known if begins.id in plan.refused],
            }
        if tracker is not None and "gives_factor" not in item:
            check = tracker.check_bill(span.bill)
            item |= {
                "gives_factor": check.factor is not None,
                "estimated_days": check.estimated_days,
                "missing": [[a.isoformat(), b.isoformat()] for a, b in ranges(check.missing)],
                "mixed": check.mixed,
            }
    return sorted(bills.values(), key=lambda item: item[CONF_BILL_FROM], reverse=True)


def _devices(
    hass: HomeAssistant, entry: ConfigEntry, tracker: CostTracker, today: date, *, months: bool = True
) -> list[dict[str, Any]]:
    ours = _registered(hass, entry)
    out = []
    for identifier, device in tracker.diary.devices.items():
        registered = ours.get(identifier)
        periods = tracker.periods.get(identifier)
        summary = {}
        for key, (period, running) in SUMMARY.items():
            label = period_label(period, running, today)
            value = getattr(periods, period).get(label) if periods else None
            summary[key] = None if value is None else {
                "period": label,
                "cost": round(value.cost, 2),
                "quantity": round(value.quantity, 3),
                "heating": round(value.heating, 2),
                "hot_water": round(value.hot_water, 2),
                "estimated_days": value.estimated_days,
                "missing_days": value.missing_days,
                # Which ones, so the page can say it: today may just not be complete yet.
                "missing": _missing_of(periods, label, today) if value.missing_days else [],
            }
        shown: dict[str, Any] = {
            "id": registered.id if registered else None,
            "name": (registered.name_by_user or registered.name) if registered else device.model,
            "unit": device.unit,
            "total": device.uses_total,
            "summary": summary,
        }
        if months:
            # What the tab of the old months needs
            shown |= {"revision": _months_revision(tracker, identifier), "years": _years(tracker, identifier, today)}
        out.append(shown)
    return out


def _registered(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, dr.DeviceEntry]:
    """The devices of ViCare Extras by their identifier.

    By the entries of ViCare Extras: looking a device up by its identifier
    changed in Home Assistant 2026.10, in a way 2026.1 does not have yet.
    """
    return {
        identifier: device
        for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        for domain, identifier in device.identifiers
        if domain == VICARE_DOMAIN
    }


def _missing_of(periods: Any, label: str, today: date) -> list[list[str]]:
    """Runs of the days of a period without a complete cost, as Period.missing_days counts them."""
    if len(label) == 10:
        first = last = date.fromisoformat(label)
    elif len(label) == 7:
        first, last = month_days(label)
    else:
        first, last = date(int(label), 1, 1), date(int(label), 12, 31)
    days = periods.day
    until = min(last, today if today.isoformat() in days else today - timedelta(days=1))
    missing = [
        day
        for day in (first + timedelta(days=i) for i in range((until - first).days + 1))
        if (cost := days.get(day.isoformat())) is None or cost.incomplete_days
    ]
    return [[a.isoformat(), b.isoformat()] for a, b in ranges(missing)]


def _years(tracker: CostTracker, identifier: str, today: date) -> list[dict[str, Any]]:
    """Every known month by year, with where it comes from."""
    device = tracker.diary.devices[identifier]
    quantities = tracker.quantities(identifier)
    viessmann = device.closed_months()
    names = [TOTAL] if device.uses_total else [HEATING, HOT_WATER]
    shown = [name for name in (HEATING, HOT_WATER, *([TOTAL] if device.uses_total else [])) if name in device.circuits]
    labels = {month_label(day) for days in quantities.values() for day in days}
    labels |= {label for circuit in device.circuits.values() for label in circuit.imported}
    now, yesterday = month_label(today), today - timedelta(days=1)
    years: dict[str, dict[str, Any]] = {}
    for label in sorted(labels, reverse=True):
        if label > now:
            continue
        first, last = month_days(label)
        days = [first + timedelta(days=i) for i in range((min(last, yesterday) - first).days + 1)]
        row: dict[str, Any] = {"month": label}
        for name in shown:
            circuit, known = device.circuits[name], quantities.get(name, {})
            values = [known[day] for day in days if day in known]
            source: str | None
            if label in viessmann.get(name, {}):
                source = "viessmann"
            elif label in circuit.imported:
                source = "entered"
            else:
                source = "running" if label == now else "measured" if values else None
            row[PAGE_CIRCUITS[name]] = {
                "value": round(sum(q.value for q in values), 3) if values else None,
                "source": source,
                "entered": circuit.imported.get(label),
                "estimated_days": sum(q.estimated for q in values),
            }
        row["missing_days"] = sum(
            not all(day in quantities.get(name, {}) for name in names if device.circuit(name).own or device.circuit(name).imported)
            for day in days
        )
        year = years.setdefault(label[:4], {"year": label[:4], "months": [], "viessmann": {}})
        year["months"].append(row)
    # Days without a value since the first month known, also of months not listed.
    first_known = month_days(min(labels))[0] if labels else today
    for year in years.values():
        start = max(date(int(year["year"]), 1, 1), first_known)
        end = min(date(int(year["year"]), 12, 31), yesterday)
        year["missing_days"] = sum(
            not all(
                day in quantities.get(name, {})
                for name in names
                if device.circuit(name).own or device.circuit(name).imported
            )
            for day in (start + timedelta(days=i) for i in range((end - start).days + 1))
        )
        for name in shown:
            month_values = [
                m[PAGE_CIRCUITS[name]]["value"] for m in year["months"] if m[PAGE_CIRCUITS[name]]["value"] is not None
            ]
            year[PAGE_CIRCUITS[name]] = round(sum(month_values), 3) if month_values else None
            year["viessmann"][PAGE_CIRCUITS[name]] = device.circuits[name].years.get(year["year"])
    return list(years.values())


# ---------------------------------------------------------------- options


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/save_options",
        vol.Required("revision"): str,
        vol.Required("changes"): {str: object},
    }
)
@callback
def websocket_save_options(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Store changed options; the update listener loads the entry again."""

    def work() -> dict[str, Any]:
        entry = _entry(hass)
        _check(msg["revision"], _revision(_shown_options(entry)), "settings")
        _loaded(entry)
        options = dict(entry.options)
        for key, value in msg["changes"].items():
            if key not in OPTION_FIELDS:
                raise _Wrong(key, "unknown")
            if value is None and key in (CONF_CALORIFIC_VALUE, CONF_SEASON_START):
                # No value: no gas energy sensors, or no costs per season.
                options.pop(key, None)
                continue
            try:
                options[key] = OPTION_FIELDS[key](value)
            except vol.Invalid:
                raise _Wrong(key, "invalid") from None
        changed = sorted(k for k in options.keys() | entry.options.keys() if options.get(k) != entry.options.get(k))
        if changed:
            _LOGGER.info("Changed on the settings page: %s", ", ".join(changed))
            if hass.config_entries.async_update_entry(entry, options=options):
                _loads_again(hass, entry)
        return {"saved": True, "changed": changed, **answer(hass, entry, stored=bool(changed))}

    _send(connection, msg, work)


# ---------------------------------------------------------------- tariffs


def _tariff(entry: ConfigEntry, key: str, sent: str | None = None) -> tuple[ConfigSubentry, CostKind]:
    """A stored tariff and its kind: that one, not the kind the page sent."""
    subentry = entry.subentries.get(key)
    kind = next((k for k in KINDS.values() if subentry is not None and subentry.subentry_type == k.subentry_type), None)
    if subentry is None or kind is None or sent not in (None, kind.name):
        raise _Refused(ERR_NOT_FOUND, "There is no such tariff")
    return subentry, kind


def _stored_bills(entry: ConfigEntry) -> dict[str, dict[str, Any]]:
    """The bills as they are stored, with their factor, by key."""
    return {read_bill(t.data[CONF_BILL]).key: dict(t.data[CONF_BILL]) for t in gas_tariffs(entry) if t.data.get(CONF_BILL)}


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/save_tariff",
        # Without one it is a new tariff.
        vol.Optional("tariff"): str,
        # Of a new one; gas without it, as before electricity was on the page.
        vol.Optional("kind"): vol.In(list(KINDS)),
        vol.Required("revision"): str,
        vol.Required("changes"): {str: object},
    }
)
@callback
def websocket_save_tariff(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Add a tariff or store a changed one, as the dialog does."""

    def work() -> dict[str, Any]:
        entry = _entry(hass)
        key = msg.get("tariff")
        current, kind = _tariff(entry, key, msg.get("kind")) if key else (None, KINDS[msg.get("kind", GAS_COSTS.name)])
        _check(msg["revision"], _revision(dict(current.data)) if current else _tariffs_revision(entry, kind), "tariff")
        coordinator = _loaded(entry)
        if kind is GAS_COSTS:
            data = _changed_tariff(entry, current, msg["changes"], gas_units(coordinator))
        else:
            data = _changed_electricity_tariff(hass, entry, current, msg["changes"], coordinator)
        _store_tariff(hass, entry, current, data, kind)
        _LOGGER.info(
            "Changed on the settings page, %s tariff %s: %s", kind.name, key or "new", ", ".join(sorted(msg["changes"]))
        )
        return {"saved": True, **answer(hass, entry, stored=True)}

    _send(connection, msg, work)


@callback
def _loads_again(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Something was stored; the entry loads again, see answer()."""
    if entry.state is ConfigEntryState.LOADED:
        hass.data.setdefault(_BEFORE, {})[entry.entry_id] = entry.runtime_data


def _changed_tariff(
    entry: ConfigEntry, current: ConfigSubentry | None, changes: Mapping[str, Any], units: set[str]
) -> dict[str, Any]:
    """The tariff as it will be stored, checked like in the dialog."""
    tariffs = gas_tariffs(entry)
    if current is not None:
        data = dict(current.data)
    else:
        # A new one starts with the values of the latest one; the date is what differs.
        data = {k: v for k, v in (dict(tariffs[-1].data) if tariffs else {}).items() if k != CONF_VALID_FROM}
    conversion = None
    for name, value in changes.items():
        if name not in TARIFF_FIELDS:
            raise _Wrong(name, "unknown")
        if value is None and name in OPTIONAL:
            data.pop(name, None)
            continue
        try:
            checked = TARIFF_FIELDS[name](value)
        except (vol.Invalid, ValueError, TypeError):
            raise _Wrong(name, "invalid") from None
        if name == CONF_CONVERSION:
            conversion = checked
        else:
            data[name] = checked
    for required in (CONF_VALID_FROM, CONF_PRICE):
        if required not in data:
            raise _Wrong(required, "required")
    valid_from = data[CONF_VALID_FROM]
    if any(t.data[CONF_VALID_FROM] == valid_from for t in tariffs if current is None or t.subentry_id != current.subentry_id):
        raise _Wrong(CONF_VALID_FROM, "date_exists")
    if conversion == BY_CALORIFIC:
        data.pop(CONF_BILL, None)
    elif conversion == BY_BILL:
        for name in (CONF_CALORIFIC, CONF_Z_NUMBER):
            data.pop(name, None)
    elif CONF_BILL in data and any(changes.get(name) is not None for name in (CONF_CALORIFIC, CONF_Z_NUMBER)):
        # As in the dialog: one of the two, said with `conversion`.
        raise _Wrong(CONF_CALORIFIC, "choose_one")
    moved = current is not None and valid_from != current.data[CONF_VALID_FROM]
    if CONF_BILL in data and (current is None or CONF_BILL not in current.data or (moved and conversion == BY_BILL)):
        # A new tariff, or one that is to take a bill now: the one that fits its days.
        data[CONF_BILL] = _best_stored(entry, current, valid_from)
    elif conversion == BY_BILL and CONF_BILL not in data:
        data[CONF_BILL] = _best_stored(entry, current, valid_from)
    for setting, error in check_conversion(data, units).items():
        raise _Wrong(setting, error)
    return data


def _changed_electricity_tariff(
    hass: HomeAssistant, entry: ConfigEntry, current: ConfigSubentry | None, changes: Mapping[str, Any], coordinator: ViCareExtrasCoordinator
) -> dict[str, Any]:
    """An electricity tariff as it will be stored: a date, a price and maybe a price sensor, as in its dialog."""
    kind = ELECTRICITY_COSTS
    if not kind_units(coordinator, kind):
        stale = any(not device.features for device in coordinator.data.values())
        raise _Wrong("base", "no_current_data" if stale else f"no_{kind.name}_device")
    tariffs = kind_tariffs(entry, kind)
    if current is not None:
        data = dict(current.data)
    else:
        data = {k: v for k, v in (dict(tariffs[-1].data) if tariffs else {}).items() if k != CONF_VALID_FROM}
    for name, value in changes.items():
        if name == CONF_PRICE_ENTITY:
            if value in (None, ""):
                data.pop(name, None)
            elif not isinstance(value, str):
                raise _Wrong(name, "invalid")
            elif wrong := check_price_entity(hass, value):
                raise _Wrong(name, wrong, {"currency": hass.config.currency})
            else:
                data[name] = value
            continue
        if name not in ELECTRICITY_FIELDS:
            raise _Wrong(name, "unknown")
        try:
            data[name] = TARIFF_FIELDS[name](value)
        except (vol.Invalid, ValueError, TypeError):
            raise _Wrong(name, "invalid") from None
    for required in ELECTRICITY_FIELDS:
        if required not in data:
            raise _Wrong(required, "required")
    valid_from = data[CONF_VALID_FROM]
    if any(t.data[CONF_VALID_FROM] == valid_from for t in tariffs if current is None or t.subentry_id != current.subentry_id):
        raise _Wrong(CONF_VALID_FROM, "date_exists")
    return data


def _best_stored(entry: ConfigEntry, current: ConfigSubentry | None, valid_from: str) -> dict[str, Any]:
    """The stored bill that fits a tariff from this day best."""
    others = [t for t in gas_tariffs(entry) if current is None or t.subentry_id != current.subentry_id]
    starts = sorted([date.fromisoformat(str(t.data[CONF_VALID_FROM])) for t in others])
    first = date.fromisoformat(valid_from)
    following = [start for start in starts if start > first]
    last = following[0] - timedelta(days=1) if following else max(first, dt_util.now().date() - timedelta(days=1))
    stored = _stored_bills(entry)
    best = best_bill(first, last, (read_bill(bill) for bill in stored.values()))
    if best is None:
        raise _Wrong(CONF_CONVERSION, "no_bill")
    return stored[best.key]


@callback
def _store_tariff(
    hass: HomeAssistant,
    entry: ConfigEntry,
    current: ConfigSubentry | None,
    data: dict[str, Any],
    kind: CostKind = GAS_COSTS,
) -> None:
    title, unique_id = tariff_title(data, hass.config.currency), tariff_unique_id(data, kind.subentry_type)
    if current is None:
        changed = hass.config_entries.async_add_subentry(
            entry,
            ConfigSubentry(data=MappingProxyType(data), subentry_type=kind.subentry_type, title=title, unique_id=unique_id),
        )
    else:
        changed = hass.config_entries.async_update_subentry(
            entry, current, title=title, data=data, unique_id=unique_id
        )
    if changed:
        _loads_again(hass, entry)


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/delete_tariff",
        vol.Required("tariff"): str,
        vol.Required("revision"): str,
    }
)
@callback
def websocket_delete_tariff(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    def work() -> dict[str, Any]:
        entry = _entry(hass)
        current, kind = _tariff(entry, msg["tariff"])
        _check(msg["revision"], _revision(dict(current.data)), "tariff")
        _loaded(entry)
        if hass.config_entries.async_remove_subentry(entry, current.subentry_id):
            _loads_again(hass, entry)
        _LOGGER.info("Deleted on the settings page: %s tariff %s", kind.name, current.subentry_id)
        return {"saved": True, **answer(hass, entry, stored=True)}

    _send(connection, msg, work)


# ---------------------------------------------------------------- bills

BILL_SCHEMA = {vol.Required(CONF_BILL_KWH): object, vol.Required(CONF_BILL_FROM): object, vol.Required(CONF_BILL_TO): object}


def _entered_bill(sent: Mapping[str, Any]) -> dict[str, Any]:
    out = {}
    for name, check in BILL_FIELDS.items():
        try:
            out[name] = check(sent[name])
        except (vol.Invalid, ValueError, TypeError):
            raise _Wrong(name, "invalid") from None
    return out


def _plan(entry: ConfigEntry, new: Bill | None, replaces: str | None) -> tuple[BillPlan, dict[str, ConfigSubentry]]:
    tariffs = gas_tariffs(entry)
    stored = _stored_bills(entry)
    if replaces is not None and replaces not in stored:
        raise _Refused(ERR_NOT_FOUND, "There is no such bill")
    old = read_bill(stored[replaces]) if replaces else None
    plan = plan_bill(spans(tariffs, dt_util.now().date()), new, old)
    return plan, {t.subentry_id: t for t in tariffs}


def _shown_plan(plan: BillPlan, tariffs: Mapping[str, ConfigSubentry], new: Bill | None) -> dict[str, Any]:
    """Which tariffs get the bill, and which another one, by the day they begin."""

    def begins(key: str) -> str:
        return str(tariffs[key].data[CONF_VALID_FROM])

    return {
        "tariffs": sorted(begins(key) for key, bill in plan.changed.items() if bill == new),
        "others": sorted(
            ({"tariff": begins(key), "from": bill.first.isoformat(), "to": bill.last.isoformat()}
             for key, bill in plan.changed.items() if bill != new),
            key=lambda item: item["tariff"],
        ),
        "split": plan.split[1].isoformat() if plan.split else None,
        "refused": sorted(begins(key) for key in plan.refused),
    }


def _nowhere(plan: BillPlan, new: Bill) -> bool:
    """Whether a bill would be in no tariff at all."""
    return new not in plan.changed.values() and plan.split is None


async def _async_checked_bill(
    hass: HomeAssistant, entry: ConfigEntry, sent: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The bill as it would be stored, and what the check says; raises _Wrong if it cannot be."""
    coordinator = _loaded(entry)
    entered = _entered_bill(sent)
    result = await async_check_bill(hass, coordinator, entry, dict(entered))
    check = result.check
    shown = {
        "error": result.error,
        "placeholders": result.placeholders,
        "quantity": round(check.quantity, 3) if check else None,
        "days": check.days if check else None,
        "estimated_days": check.estimated_days if check else None,
        "missing": [[a.isoformat(), b.isoformat()] for a, b in ranges(check.missing)] if check else [],
        "factor": result.stored["factor"] if result.stored else None,
    }
    return (result.stored or {}), shown


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/check_bill",
        vol.Required("bill"): BILL_SCHEMA,
        vol.Optional("replaces"): str,
    }
)
@async_response
async def websocket_check_bill(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """The factor of a bill while it is typed, and which tariffs would take it."""

    async def work() -> dict[str, Any]:
        entry = _entry(hass)
        stored, shown = await _async_checked_bill(hass, entry, msg["bill"])
        if stored:
            new = read_bill(stored)
            plan, tariffs = _plan(entry, new, msg.get("replaces"))
            shown |= _shown_plan(plan, tariffs, new)
            if _nowhere(plan, new):
                shown["error"] = "bill_no_tariff"
        return shown

    await _async_send(connection, msg, work())


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/save_bill",
        vol.Required("revision"): str,
        vol.Required("bill"): BILL_SCHEMA,
        vol.Optional("replaces"): str,
    }
)
@async_response
async def websocket_save_bill(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Store a bill in every tariff it belongs to, and nothing if it cannot be."""

    async def work() -> dict[str, Any]:
        entry = _entry(hass)
        _check(msg["revision"], _tariffs_revision(entry), "tariffs")
        stored, shown = await _async_checked_bill(hass, entry, msg["bill"])
        if not stored:
            raise _Wrong("base", shown["error"] or "invalid", shown["placeholders"])
        # The check took a moment, in which somebody else can have changed something.
        _check(msg["revision"], _tariffs_revision(entry), "tariffs")
        new = read_bill(stored)
        plan, tariffs = _plan(entry, new, msg.get("replaces"))
        if _nowhere(plan, new):
            raise _Wrong("base", "bill_no_tariff")
        _store_plan(hass, entry, plan, tariffs, stored)
        return {"saved": True, **_shown_plan(plan, tariffs, new), **answer(hass, entry, stored=True)}

    await _async_send(connection, msg, work())


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/delete_bill",
        vol.Required("revision"): str,
        vol.Required("bill"): str,
    }
)
@callback
def websocket_delete_bill(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Take a bill out of its tariffs; they take their next best one."""

    def work() -> dict[str, Any]:
        entry = _entry(hass)
        _check(msg["revision"], _tariffs_revision(entry), "tariffs")
        _loaded(entry)
        plan, tariffs = _plan(entry, None, msg["bill"])
        if plan.refused:
            raise _Wrong("base", "bill_needed", {"tariffs": ", ".join(_shown_plan(plan, tariffs, None)["refused"])})
        _store_plan(hass, entry, plan, tariffs, None)
        return {"saved": True, **_shown_plan(plan, tariffs, None), **answer(hass, entry, stored=True)}

    _send(connection, msg, work)


@callback
def _store_plan(
    hass: HomeAssistant,
    entry: ConfigEntry,
    plan: BillPlan,
    tariffs: Mapping[str, ConfigSubentry],
    new: dict[str, Any] | None,
) -> None:
    """Store all tariffs of a bill in one go: no await in between, so the entry loads once."""
    stored = _stored_bills(entry)
    if new is not None:
        stored[read_bill(new).key] = new
    for key, bill in plan.changed.items():
        data = {k: v for k, v in tariffs[key].data.items() if k not in (CONF_CALORIFIC, CONF_Z_NUMBER)}
        _store_tariff(hass, entry, tariffs[key], {**data, CONF_BILL: stored[bill.key]})
    if plan.split is not None and new is not None:
        key, first = plan.split
        data = {**tariffs[key].data, CONF_VALID_FROM: first.isoformat(), CONF_BILL: new}
        _store_tariff(hass, entry, None, data)
    _LOGGER.info(
        "Changed on the settings page: the bill of %s gas tariff(s)%s",
        len(plan.changed),
        ", and a new one" if plan.split else "",
    )


# ---------------------------------------------------------------- months


def _device(hass: HomeAssistant, coordinator: ViCareExtrasCoordinator, device_id: str) -> str:
    device = dr.async_get(hass).async_get(device_id)
    for domain, identifier in device.identifiers if device else ():
        if domain == VICARE_DOMAIN and identifier in coordinator.data:
            return identifier
    raise _Refused(ERR_NOT_FOUND, "There is no such device")


@require_admin
@websocket_command({vol.Required("type"): f"{DOMAIN}/settings/read_table", vol.Required("text"): str})
@callback
def websocket_read_table(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Months from a pasted table, while it is pasted; nothing is checked against the diary yet."""
    table = read_table(msg["text"][:200_000])
    connection.send_result(
        msg["id"],
        {
            "months": table.months,
            "problems": [{"line": line, "error": error, "cell": cell} for line, error, cell in table.problems],
            "columns": table.columns,
        },
    )


async def _async_months(
    hass: HomeAssistant, device_id: str, months: list[dict[str, Any]], removed: dict[str, set[str]], dry_run: bool, revision: str | None
) -> dict[str, Any]:
    """Check months or store them with the action's rules; one reload afterwards."""
    from .cost_tracker import CostTracker, TrackerStopped

    entry = _entry(hass)
    async with months_lock(hass):
        coordinator = _loaded(entry)
        identifier = _device(hass, coordinator, device_id)
        if coordinator.gas is not None and not coordinator.gas.readable:
            raise _Wrong("base", "gas_diary_unreadable")
        if revision is not None:
            _check(revision, _months_revision(coordinator.gas, identifier), "months")
        try:
            entered = read_months(SCHEMA_IMPORT({"months": months})["months"]) if months else {}
        except vol.Invalid:
            raise _Wrong("months", "invalid") from None
        except HomeAssistantError as err:
            raise _Wrong("months", err.translation_key or "invalid", err.translation_placeholders) from None
        # Without a diary yet, as the action: entering starts one.
        tracker = coordinator.gas or CostTracker(hass, entry, GAS_COSTS, [], None, preview=True)
        try:
            if dry_run:
                checked = await tracker.async_import_months(coordinator.data, identifier, entered, True)
                if checked is None:
                    raise _Wrong("months", "no_current_data", {"device": coordinator.data[identifier].model})
                return {"saved": False, **checked}
            changed = await tracker.async_change_months(coordinator.data, identifier, entered, removed)
            if changed is None:
                raise _Wrong("months", "no_current_data", {"device": coordinator.data[identifier].model})
        except TrackerStopped:
            raise _Wrong("base", "reloaded") from None
        except HomeAssistantError as err:
            raise _Wrong("months", err.translation_key or "invalid", err.translation_placeholders) from None
        if changed:
            if not still_loaded(coordinator):
                raise _Wrong("base", "reloaded")
            _LOGGER.info("Changed on the settings page: %s entered month(s), %s taken out", len(entered), len(removed))
            await hass.config_entries.async_reload(entry.entry_id)
    return {"saved": True, **answer(hass, entry)}


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/check_months",
        vol.Required("device_id"): str,
        vol.Required("months"): [dict],
    }
)
@async_response
async def websocket_check_months(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """What the action import_gas_months would answer; nothing is stored."""
    await _async_send(connection, msg, _async_months(hass, msg["device_id"], msg["months"], {}, True, None))


@require_admin
@websocket_command(
    {
        vol.Required("type"): f"{DOMAIN}/settings/save_months",
        vol.Required("device_id"): str,
        vol.Required("revision"): str,
        vol.Optional("months", default=[]): [dict],
        # {month: [heating, hot_water]}: entered values to take out again
        vol.Optional("removed", default={}): {str: [vol.In(list(CIRCUITS))]},
    }
)
@async_response
async def websocket_save_months(hass: HomeAssistant, connection: ActiveConnection, msg: dict[str, Any]) -> None:
    """Enter months, change entered ones or take them out, in one step."""
    removed = {label: {CIRCUITS[name] for name in names} for label, names in msg["removed"].items()}
    await _async_send(
        connection, msg, _async_months(hass, msg["device_id"], msg["months"], removed, False, msg["revision"])
    )
