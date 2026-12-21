"""The texts of the settings page, in the language of the reader.

Every language is one file, translations/<language>.json. The page's own texts
are in its section ``common`` with ``page_`` in front. What a setting is called,
what it does and what can be wrong with it come from the dialogs, so the page
and the dialogs say the same. Nothing here knows which languages there are.

A text is looked up in the language with its region (pt-BR), then without (pt),
then in English. A file that cannot be read is logged and left out.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

TRANSLATIONS = Path(__file__).parent / "translations"
PAGE = "page_"


def _files(language: str) -> list[Path]:
    """The files for a language, the next best ones first."""
    try:
        # By name, not by path: the language comes from a browser.
        files = {path.stem: path for path in TRANSLATIONS.glob("*.json")}
    except OSError as err:
        _LOGGER.error("Cannot read the languages, texts are in English: %s", err)
        return []
    names = dict.fromkeys(("en", language.split("-")[0], language))
    return [files[name] for name in names if name in files]


def _add_step(texts: dict[str, Any], context: str, step: dict[str, Any]) -> None:
    """Labels and help of a dialog, kept apart by where they are used: the same
    setting can mean something else in the options than in a tariff."""
    texts["label"][context] |= step.get("data", {})
    texts["help"][context] |= step.get("data_description", {})
    for section in step.get("sections", {}).values():
        texts["label"][context] |= section.get("data", {})
        texts["help"][context] |= section.get("data_description", {})


def read_page_texts(language: str) -> dict[str, Any]:
    """The texts of the page: its own, and those of the dialogs and actions it shares.

    Labels and help are by context, ``options``, ``tariff`` (gas) and
    ``electricity_tariff``. Reads files and never raises.
    """
    texts: dict[str, Any] = {
        "text": {},
        "label": {"options": {}, "tariff": {}, "electricity_tariff": {}},
        "help": {"options": {}, "tariff": {}, "electricity_tariff": {}},
        "error": {},
    }
    for path in _files(language):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            _add_step(texts, "options", data["options"]["step"]["init"])
            tariff = data["config_subentries"]["gas_tariff"]
            _add_step(texts, "tariff", tariff["step"]["user"])
            texts["error"] |= tariff["error"]
            texts["error"] |= {key: item["message"] for key, item in data["exceptions"].items()}
            texts["text"] |= {
                key.removeprefix(PAGE): text for key, text in data["common"].items() if key.startswith(PAGE)
            }
        except Exception as err:  # noqa: BLE001 - the page shows what there is
            _LOGGER.error("Cannot use %s for the settings page: %r", path.name, err)
            continue
        # Apart: without them the texts of gas are still there.
        try:
            electricity = data["config_subentries"]["electricity_tariff"]
            _add_step(texts, "electricity_tariff", electricity["step"]["user"])
            # What is wrong with a price sensor; the errors of gas stay as they are.
            gas = data["config_subentries"]["gas_tariff"]["error"]
            texts["error"] |= {key: text for key, text in electricity["error"].items() if key not in gas}
            # Why there is nothing to store: no device reports its electricity.
            texts["error"] |= {key: text for key, text in electricity["abort"].items() if key.startswith("no_")}
        except Exception as err:  # noqa: BLE001 - the page shows what there is
            _LOGGER.error("Cannot use %s for the settings page: %r", path.name, err)
    return texts
