"""Finds what Home Assistant reports about the code of ViCare Extras.

Home Assistant announces a call that stops working in a later release in its
log, not as a Python warning. Reports about other integrations and libraries
are left alone.
"""

from __future__ import annotations

import logging

# Not from const.py: that would import the integration before watch() listens.
DOMAIN = "vicare_extras"

# helpers/frame.py ("Detected that custom integration ...", also blocking calls),
# helpers/deprecation.py ("The deprecated ... was used from ..."), and reports of
# single integrations and registries in words of their own.
_REPORTS = ("Detected ", "deprecated", "will stop working", "Ignoring request", "create a bug report")
# helpers/entity.py, when a state takes long: that is the machine the tests run on.
_SLOW = "Updating state for "


class _Collector(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.found: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        text = record.getMessage()
        if DOMAIN in text and not text.startswith(_SLOW) and any(word in text for word in _REPORTS):
            self.found.append(text)


_COLLECTOR = _Collector()


def watch() -> None:
    """Listen from now on, also while the test modules import the integration."""
    logging.getLogger().addHandler(_COLLECTOR)


def take() -> list[str]:
    """The reports since the last call."""
    found, _COLLECTOR.found = _COLLECTOR.found, []
    return found
