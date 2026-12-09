"""quality_scale.yaml lists every rule (hassfest does not check custom integrations)."""

from __future__ import annotations

from pathlib import Path
import re

import pytest
import yaml

FILE = Path(__file__).parent.parent / "custom_components" / "vicare_extras" / "quality_scale.yaml"

RULES = {
    "bronze": [
        "action-setup", "appropriate-polling", "brands", "common-modules", "config-flow",
        "config-flow-test-coverage", "dependency-transparency", "docs-actions", "docs-conditions",
        "docs-high-level-description", "docs-installation-instructions", "docs-removal-instructions",
        "docs-triggers", "entity-event-setup", "entity-unique-id", "has-entity-name", "runtime-data",
        "test-before-configure", "test-before-setup", "unique-config-entry",
    ],
    "silver": [
        "action-exceptions", "config-entry-unloading", "docs-configuration-parameters",
        "docs-installation-parameters", "entity-unavailable", "integration-owner",
        "log-when-unavailable", "parallel-updates", "reauthentication-flow", "test-coverage",
    ],
    "gold": [
        "devices", "diagnostics", "discovery", "discovery-update-info", "docs-data-update",
        "docs-examples", "docs-known-limitations", "docs-supported-devices", "docs-supported-functions",
        "docs-troubleshooting", "docs-use-cases", "dynamic-devices", "entity-category",
        "entity-device-class", "entity-disabled-by-default", "entity-translations",
        "exception-translations", "icon-translations", "reconfiguration-flow", "repair-issues",
        "stale-devices",
    ],
    "platinum": ["async-dependency", "inject-websession", "strict-typing"],
}

# hassfest: a comment must say what is missing, not point to a pull request.
PULL_REQUEST = re.compile(
    r"github\.com/[\w.-]+/[\w.-]+/pull/\d+|[\w.-]+/[\w.-]+#\d+|\bPR\s*#?\d+|(?<![\w&/])#\d{3,}\b",
    re.IGNORECASE,
)


class _UniqueKeyLoader(yaml.SafeLoader):
    """safe_load keeps the last of two equal keys; refuse them instead."""

    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(key, deep=deep) for key, _ in node.value]
        if duplicates := sorted({key for key in keys if keys.count(key) > 1}):
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate keys {duplicates}", node.start_mark
            )
        return super().construct_mapping(node, deep)


def _rules() -> dict[str, str | dict[str, str]]:
    return yaml.load(FILE.read_text(), Loader=_UniqueKeyLoader)["rules"]


async def test_duplicate_rules_are_refused() -> None:
    with pytest.raises(yaml.constructor.ConstructorError):
        yaml.load("rules:\n  strict-typing: done\n  strict-typing: todo\n", Loader=_UniqueKeyLoader)


async def test_every_rule_is_listed_once() -> None:
    expected = [rule for tier in RULES.values() for rule in tier]
    assert len(expected) == 54
    assert sorted(_rules()) == sorted(expected)


async def test_statuses_and_comments() -> None:
    for name, value in _rules().items():
        if isinstance(value, str):
            assert value in ("todo", "done"), name
            continue
        assert set(value) == {"status", "comment"}, name
        assert value["status"] in ("todo", "done", "exempt"), name
        assert value["comment"].strip(), name
        assert not PULL_REQUEST.search(value["comment"]), name
