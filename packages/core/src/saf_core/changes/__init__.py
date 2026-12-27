"""Ticket changes, made only after a person approved exactly them (issue #102). Off by default.

This package exports what the *proposing* side needs. Approving and applying live in
``saf_core.changes.applier`` and are deliberately not imported here: the MCP server must not load
code that can change a ticket.
"""

from .config import ChangesConfig, load_changes_config
from .models import ChangeDraft, ChangeState
from .store import ChangeDesk, ChangeRecords, ChangeStore

__all__ = [
    "ChangeDesk",
    "ChangeDraft",
    "ChangeRecords",
    "ChangeState",
    "ChangeStore",
    "ChangesConfig",
    "load_changes_config",
]
