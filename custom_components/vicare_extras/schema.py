"""The schema library, for the schemas of the actions, flows and repairs.

Home Assistant 2026.9 replaced voluptuous with probatio and registers it
under the name voluptuous, so importing voluptuous gets probatio there and
keeps older releases working. Type checks use probatio, which Home
Assistant's APIs are annotated with.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import probatio as vol
else:
    import voluptuous as vol

__all__ = ["vol"]
