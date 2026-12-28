"""Switch per heating circuit: keep the program the schedule started.

heating.circuits.N.operating.programs.forcedLastFromSchedule - Viessmann:
"last program which was enabled by schedule and it's sustained until
deactivation. It can be activated if device is in any of heating operating
modes." Commands activate / deactivate, without parameters.
"""

from __future__ import annotations

import re
from typing import Any

from homeassistant.components.switch import SwitchEntity

from .commands import async_execute
from .coordinator import ExtrasDevice, ViCareExtrasCoordinator
from .descriptions import prop
from .entity import ViCareExtrasBaseEntity

_FORCED = re.compile(r"heating\.circuits\.(\d+)\.operating\.programs\.forcedLastFromSchedule")
COMMANDS = {"activate", "deactivate"}


def _key(circuit: str) -> str:
    return f"circuit_{circuit}_hold_schedule_program"


def forced_program_circuits(device: ExtrasDevice) -> list[str]:
    """Circuits whose forcedLastFromSchedule feature offers both commands."""
    circuits = []
    for name, feature in device.features.items():
        m = _FORCED.fullmatch(name)
        commands = feature.get("commands")
        if m and feature.get("isEnabled", True) and isinstance(commands, dict) and commands.keys() >= COMMANDS:
            circuits.append(m[1])
    return sorted(circuits)


def program_switch_keys(device: ExtrasDevice, skip: frozenset[str] = frozenset()) -> set[str]:
    """Unique-id keys of the program switches, without those the core took over (core_overlap.py)."""
    return {_key(c) for c in forced_program_circuits(device)} - skip


class HoldScheduleProgramSwitch(ViCareExtrasBaseEntity, SwitchEntity):
    """On: the program the schedule started keeps running until switched off."""

    _attr_translation_key = "circuit_hold_schedule_program"

    def __init__(self, coordinator: ViCareExtrasCoordinator, device: ExtrasDevice, circuit: str) -> None:
        super().__init__(coordinator, device, _key(circuit))
        self._feature_name = f"heating.circuits.{circuit}.operating.programs.forcedLastFromSchedule"
        self._attr_translation_placeholders = {"circuit": circuit}

    @property
    def available(self) -> bool:
        return super().available and self.feature(self._feature_name) is not None

    @property
    def is_on(self) -> bool | None:
        f = self.feature(self._feature_name)
        active = None if f is None else prop(f, "active")
        return None if active is None else bool(active)

    async def _run(self, command: str, active: bool) -> None:
        await async_execute(
            self.hass, self.coordinator, self._identifier, self._feature_name, command, None, {"active": active}
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._run("activate", True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._run("deactivate", False)


def program_switches(coordinator: ViCareExtrasCoordinator, device: ExtrasDevice) -> list[HoldScheduleProgramSwitch]:
    keys = program_switch_keys(device, coordinator.overlap(device.identifier)[0])
    return [
        HoldScheduleProgramSwitch(coordinator, device, c)
        for c in forced_program_circuits(device)
        if _key(c) in keys
    ]
