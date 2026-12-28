"""Repair flows: hand entity IDs to the core, and report new data points.

New data points (datapoint_report.py): the flow shows the report and the link
to the filled-in issue on GitHub. Confirming sends nothing, it only marks
the data points as done.

Taken-over entities: when the core ViCare integration takes over a value, Extras removes its own
entity at the next start (core_overlap.py) and raises the repair issue
`core_takeover`. Its fix gives each core entity the entity ID the Extras
entity had, so automations, scripts and dashboards keep working, and the
history of that entity ID goes on. Settings the user gave the Extras entity
(name, icon, area, labels) go to the core entity where it has none.

Nothing is renamed without the user's confirmation: the core entity ID may
be one the user chose, and automations may already use it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.automation import automations_with_entity
from homeassistant.components.repairs import RepairsFlow
from homeassistant.components.script import scripts_with_entity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from .const import DOMAIN, VICARE_DOMAIN
from .coordinator import ViCareExtrasConfigEntry
from .core_overlap import (
    ISSUE_CORE_TAKEOVER,
    async_create_takeover_issue,
    format_moves,
    issue_moves,
)
from .datapoint_report import ISSUE_NEW_DATAPOINTS, DatapointReport, report_text, report_url
from .schema import vol

if TYPE_CHECKING:
    # Home Assistant 2026.1 does not have it yet.
    from homeassistant.components.repairs import RepairsFlowResult

NONE = "-"


def core_entity_id(hass: HomeAssistant, move: dict[str, Any]) -> str | None:
    """Return the current entity ID of the core entity of a move."""
    return er.async_get(hass).async_get_entity_id(move["domain"], VICARE_DOMAIN, move["unique_id"])


def references(hass: HomeAssistant, entity_ids: list[str]) -> str:
    """Return the automations and scripts that use any of the entity IDs."""
    found: set[str] = set()
    for entity_id in entity_ids:
        found.update(automations_with_entity(hass, entity_id))
        found.update(scripts_with_entity(hass, entity_id))
    return ", ".join(f"`{entity_id}`" for entity_id in sorted(found)) or NONE


def async_apply_moves(
    hass: HomeAssistant, moves: list[dict[str, Any]]
) -> tuple[list[str], list[dict[str, Any]]]:
    """Give each core entity the old Extras entity ID.

    Returns the moved entity IDs and the moves that could not be done: the
    core entity is gone, or something else uses the old entity ID.
    """
    registry = er.async_get(hass)
    moved: list[str] = []
    skipped: list[dict[str, Any]] = []
    for move in moves:
        old = move["old"]
        current = core_entity_id(hass, move)
        if current == old:
            moved.append(old)
            continue
        core = None if current is None else registry.async_get(current)
        if core is None or registry.async_is_registered(old) or hass.states.get(old):
            skipped.append(move)
            continue
        changes: dict[str, Any] = {"new_entity_id": old}
        for setting in ("name", "icon", "area_id"):
            if move.get(setting) and getattr(core, setting) is None:
                changes[setting] = move[setting]
        if move.get("labels"):
            changes["labels"] = set(core.labels) | set(move["labels"])
        registry.async_update_entity(core.entity_id, **changes)
        moved.append(old)
    return moved, skipped


class CoreTakeoverRepairFlow(RepairsFlow):
    """Confirm, then rename the core entities to the old Extras entity IDs."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        issue = ir.async_get(self.hass).async_get_issue(DOMAIN, ISSUE_CORE_TAKEOVER)
        moves = issue_moves(issue.data if issue else None)
        if not moves:
            return self.async_abort(reason="nothing_to_move")
        if user_input is not None:
            _, skipped = async_apply_moves(self.hass, moves)
            if not skipped:
                return self.async_create_entry(data={})
            # Keep the issue for what is left, with the reason in the flow.
            async_create_takeover_issue(self.hass, skipped)
            return self.async_abort(
                reason="not_all_moved",
                description_placeholders={"skipped": format_moves(skipped)},
            )
        current = {move["old"]: core_entity_id(self.hass, move) for move in moves}
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "moves": format_moves(moves, current),
                "old_used_by": references(self.hass, list(current)),
                "core_used_by": references(
                    self.hass,
                    [entity_id for old, entity_id in current.items() if entity_id and entity_id != old],
                ),
            },
        )


class NewDatapointsRepairFlow(RepairsFlow):
    """Show the report with the link to GitHub, then do not bring it up again."""

    def __init__(self) -> None:
        # The data points on the form
        self._shown: set[str] = set()

    def _report(self) -> DatapointReport | None:
        entries: list[ViCareExtrasConfigEntry] = self.hass.config_entries.async_loaded_entries(DOMAIN)
        return entries[0].runtime_data.datapoints if entries else None

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> RepairsFlowResult:
        report = self._report()
        if report is None or not report.open:
            return self.async_abort(reason="nothing_to_report")
        # More came in while the form was open: show it again with them.
        if user_input is not None and report.open_keys() <= self._shown:
            report.async_confirm(self._shown)
            return self.async_create_entry(data={})
        self._shown = report.open_keys()
        values = report.values()
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={
                "url": report_url(report.open, report.version, values),
                "report": report_text(report.open, report.version, values),
            },
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create the fix flow of a repair issue of ViCare Extras."""
    if issue_id == ISSUE_NEW_DATAPOINTS:
        return NewDatapointsRepairFlow()
    return CoreTakeoverRepairFlow()
