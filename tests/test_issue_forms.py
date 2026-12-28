"""The issue forms in .github: GitHub drops a form with a mistake without a word."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

import pytest
import yaml

FOLDER = Path(__file__).parent.parent / ".github" / "ISSUE_TEMPLATE"
FORMS = sorted(path for path in FOLDER.glob("*.yml") if path.name != "config.yml")
# The attributes GitHub knows per element type.
ATTRIBUTES = {
    "markdown": {"value"},
    "input": {"label", "description", "placeholder", "value"},
    "textarea": {"label", "description", "placeholder", "value", "render"},
    "checkboxes": {"label", "description", "options"},
}


def _load(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", FORMS, ids=lambda path: path.stem)
def test_form(path: Path) -> None:
    form = _load(path)
    assert form["name"] and form["description"] and form["labels"]
    fields = [item for item in form["body"] if item["type"] != "markdown"]
    for item in form["body"]:
        attributes = item["attributes"]
        assert set(attributes) <= ATTRIBUTES[item["type"]]
        # A placeholder like 2026.12 without quotes is a number, which GitHub rejects.
        assert all(isinstance(value, str) for key, value in attributes.items() if key != "options")
        for option in attributes.get("options", []):
            assert set(option) <= {"label", "required"}
            assert isinstance(option["label"], str)
    ids = [item["id"] for item in fields]
    labels = [item["attributes"]["label"] for item in fields]
    assert all(re.fullmatch(r"[A-Za-z0-9_-]+", item_id) for item_id in ids)
    assert len(set(ids)) == len(ids)
    assert len(set(labels)) == len(labels)


def test_required_fields_of_a_bug_report() -> None:
    body = _load(FOLDER / "bug_report.yml")["body"]
    required = {item["id"] for item in body if item.get("validations", {}).get("required")}
    assert required == {"extras_version", "ha_version", "model", "actual", "expected"}
    checked = next(item for item in body if item.get("id") == "checked")
    assert all(option["required"] is True for option in checked["attributes"]["options"])


def test_blank_issues_stay_allowed() -> None:
    """report_url() opens a filled-in issue without a form."""
    config = _load(FOLDER / "config.yml")
    assert config["blank_issues_enabled"] is True
    for link in config["contact_links"]:
        assert set(link) == {"name", "url", "about"}
        assert link["url"].startswith("https://")
