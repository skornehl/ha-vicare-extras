"""Tell the user about new data points and prepare the GitHub issue for them.

When a device has data points nobody knows (datapoint_catalog.py), one repair
issue lists them. Its fix flow (repairs.py) shows the whole report and a link
that opens a new issue of ViCare Extras on GitHub, filled in. Nothing is
sent from here: the user opens the link, reads the text and submits it.

The report has the names, types and current values of the data points, the model
of the device and the versions of Home Assistant and ViCare Extras. A value that
may be personal, a serial number or an ID is masked (datapoint_values.py).

Each data point is brought up once. Confirming the repair or ignoring it is
remembered for its data points, also when they vanish and come back; only
others raise a repair again. What was found is kept too, so an open repair
does not depend on the device being online. Values are not kept: they are read
when the repair is opened, and a changed value is no news.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Mapping
import logging
import re
from typing import Any
from urllib.parse import quote, urlencode

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration

from .const import DOMAIN
from .coordinator import ExtrasDevice, ViCareExtrasCoordinator
from .core_overlap import DOCUMENTATION_URL
from .datapoint_catalog import Catalog, load_catalog, new_datapoints, shown_datapoints
from .datapoint_values import current_values

_LOGGER = logging.getLogger(__name__)

ISSUE_NEW_DATAPOINTS = "new_datapoints"
STORE_VERSION = 1

# GitHub refuses long addresses. Who is not signed in is sent to the login page
# with the address encoded once more, so that is what is measured. It was still
# accepted at 6900 characters and lost at 7100.
MAX_URL = 6500
LABEL = "new-datapoint"
_MAX_MODEL = 60
_MAX_MODELS = 200

# model -> data point -> type
Found = dict[str, dict[str, str]]
# model -> data point -> current value, safe to publish
type Values = Mapping[str, Mapping[str, str]]
NO_VALUES: Values = {}


def datapoints_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}.datapoints")


def safe_model(model: str) -> str:
    """The model as Viessmann names it, without anything that may be a serial number or an address."""
    words = str(model).replace("_", " ").split()
    # E3_Vitodens_300_0419: up to four digits in a word, seven in a row of words.
    text = " ".join("#" if "@" in word or sum(map(str.isdigit, word)) > 4 else word for word in words)
    text = re.sub(r"[^A-Za-z0-9 .,+/()#-]", "", text)
    text = re.sub(r"\d(?:[ .,+/()-]*\d){7,}", "#", text)
    return text[:_MAX_MODEL].strip() or "unknown"


def _lines(found: Found, values: Values) -> list[str]:
    """One line per feature under the model it was found on."""
    lines: list[str] = []
    for model, points in sorted(found.items()):
        features: dict[str, list[str]] = {}
        for key, kind in sorted(points.items()):
            feature, _, prop = key.partition(" ")
            value = values.get(model, {}).get(key)
            features.setdefault(feature, []).append(f"{prop} [{kind}]" + (f" = {value}" if value else ""))
        lines.append(f"{model}:")
        lines += [f"  {feature}: {', '.join(props)}" for feature, props in features.items()]
    return lines


def _models(found: Found) -> str:
    text = ", ".join(sorted(found))
    return text if len(text) <= _MAX_MODELS else f"{text[:_MAX_MODELS]}..."


def _text(lines: list[str], version: str) -> str:
    """The report as a Markdown code block: a name in it is never read as Markdown."""
    head = f"ViCare Extras {version}, Home Assistant {HA_VERSION}"
    return "\n".join(["```", head, "", *lines, "```"])


def report_text(found: Found, version: str, values: Values = NO_VALUES) -> str:
    """The whole report, to copy by hand."""
    return _text(_lines(found, values), version)


def report_url(found: Found, version: str, values: Values = NO_VALUES) -> str:
    """A new issue on GitHub, filled in; the list is cut when the address gets too long.

    Title and body, not the fields of an issue form: the GitHub app opens such a
    link itself, does not know forms and leaves the text empty.
    """
    title = f"New data points: {_models(found)}"

    def url(lines: list[str]) -> str:
        fields = {
            "title": title,
            "labels": LABEL,
            "body": _text(lines, version),
        }
        return f"{DOCUMENTATION_URL}/issues/new?{urlencode(fields, quote_via=quote, safe='')}"

    def length(kept: int) -> int:
        return len(quote(url(_cut(lines, kept)), safe=""))

    lines = _lines(found, values)
    if length(len(lines)) <= MAX_URL:
        return url(lines)
    # Every line makes a cut list longer, so the most that fit are found by halving.
    fitting = bisect_right(range(len(lines)), MAX_URL, key=length)
    return url(_cut(lines, max(fitting - 1, 0)))


def _cut(lines: list[str], kept: int) -> list[str]:
    if kept == len(lines):
        return lines
    return [*lines[:kept], f"... {len(lines) - kept} more lines, please copy them from the repair in Home Assistant"]


def _keys(found: Found) -> set[str]:
    return {key for points in found.values() for key in points}


class DatapointReport:
    """Keeps the repair issue in step with what the devices report."""

    def __init__(
        self, hass: HomeAssistant, coordinator: ViCareExtrasCoordinator, catalog: Catalog, version: str
    ) -> None:
        self._hass = hass
        self._coordinator = coordinator
        self._catalog = catalog
        self._store = datapoints_store(hass, coordinator.config_entry.entry_id)
        self._shape: int | None = None
        self.version = version
        # What the repair issue lists
        self.open: Found = {}
        # Confirmed or ignored: never brought up again
        self.done: set[str] = set()

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        try:
            if stored:
                self.open = {model: dict(points) for model, points in stored["open"].items()}
                self.done = set(stored["done"])
        except (AttributeError, KeyError, TypeError, ValueError):
            _LOGGER.warning("The stored list of reported data points cannot be read, starting a new one")
            self.open, self.done = {}, set()

    def _dump(self) -> dict[str, Any]:
        return {"open": self.open, "done": sorted(self.done)}

    def _issue(self) -> ir.IssueEntry | None:
        return ir.async_get(self._hass).async_get_issue(DOMAIN, ISSUE_NEW_DATAPOINTS)

    @callback
    def async_update(self) -> None:
        """Look for new data points when the devices, features or properties changed."""
        if self._shape is not None and self._shape == self._coordinator.shape:
            return
        self._shape = self._coordinator.shape
        try:
            self._update()
        except Exception:  # noqa: BLE001 - the values matter more than this report
            _LOGGER.debug("Could not look for new data points", exc_info=True)

    def _update(self) -> None:
        found: Found = {}
        shown: set[str] = set()
        for device in (self._coordinator.data or {}).values():
            if points := new_datapoints(device, self._catalog):
                found.setdefault(safe_model(device.model), {}).update(points)
            if self.open:
                shown |= shown_datapoints(device)
        before = self._dump()
        listed = _keys(self.open)
        issue = self._issue()
        ignored = issue is not None and issue.dismissed_version is not None
        # An update of ViCare Extras or of the core may know them by now.
        self._keep(lambda key: key not in shown and not self._catalog.knows(key))
        if ignored:
            self.done |= listed - _keys(self.open)
        fresh = _keys(found) - self.done - _keys(self.open)
        if fresh and ignored:
            # Ignored: that was for the data points listed so far. The new ones
            # need an issue that is not ignored, with only them.
            self.done |= _keys(self.open)
            self.open = {}
            ir.async_delete_issue(self._hass, DOMAIN, ISSUE_NEW_DATAPOINTS)
        for model, points in found.items():
            for key, kind in points.items():
                if key not in self.done:
                    self.open.setdefault(model, {})[key] = kind
        if self._dump() != before:
            self._save()
        self._show()

    def _save(self) -> None:
        # Not started right here: see async_confirm.
        self._hass.async_create_task(
            self._store.async_save(self._dump()), f"{DOMAIN} data points", eager_start=False
        )

    def _keep(self, wanted: Callable[[str], bool]) -> None:
        kept = {
            model: {key: kind for key, kind in points.items() if wanted(key)}
            for model, points in self.open.items()
        }
        self.open = {model: points for model, points in kept.items() if points}

    def _show(self) -> None:
        if not self.open:
            ir.async_delete_issue(self._hass, DOMAIN, ISSUE_NEW_DATAPOINTS)
            return
        ir.async_create_issue(
            self._hass,
            DOMAIN,
            ISSUE_NEW_DATAPOINTS,
            is_fixable=True,
            # Comes back at every start while it is open; Home Assistant
            # remembers by itself that it is ignored.
            is_persistent=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_NEW_DATAPOINTS,
            translation_placeholders={"count": str(len(_keys(self.open)))},
        )

    @callback
    def async_confirm(self, keys: set[str]) -> None:
        """The user is done with these data points.

        Without waiting for the disk: Home Assistant deletes the issue right
        after the flow, and none may be raised for others in between.
        """
        self.done |= keys
        self._keep(lambda key: key not in keys)
        self._save()

    def open_keys(self) -> set[str]:
        return _keys(self.open)

    def values(self) -> Values:
        """The current values of the open data points, from the data the core already fetched."""
        devices: dict[str, list[ExtrasDevice]] = {}
        for device in (self._coordinator.data or {}).values():
            devices.setdefault(safe_model(device.model), []).append(device)
        return {model: current_values(devices.get(model, []), points) for model, points in self.open.items()}

    @callback
    def async_stop(self) -> None:
        """Take the issue away while the entry is not loaded.

        Not an ignored one: deleting it would forget that it is ignored.
        """
        issue = self._issue()
        if issue is not None and issue.dismissed_version is None:
            ir.async_delete_issue(self._hass, DOMAIN, ISSUE_NEW_DATAPOINTS)


async def async_start_report(hass: HomeAssistant, coordinator: ViCareExtrasCoordinator) -> DatapointReport:
    """Load what is known and look at the devices now and after every change."""
    integration = await async_get_integration(hass, DOMAIN)
    catalog = await hass.async_add_executor_job(load_catalog)
    report = DatapointReport(hass, coordinator, catalog, str(integration.version))
    await report.async_load()
    entry = coordinator.config_entry
    entry.async_on_unload(report.async_stop)
    entry.async_on_unload(coordinator.async_add_listener(report.async_update))
    report.async_update()
    return report
