"""Customer replies, sent only after a person approved the exact text (H-07, ADR-013).

This package exports what the *preparing* side needs. Approving and sending live in
``saf_core.replies.sender`` and are deliberately not imported here: the MCP server must not load
code that can send.
"""

from .config import RepliesConfig, load_replies_config
from .desk import ReplyDesk, ReplyProposal, ReplyRecords
from .gate import ReplyGate, ReplyRules
from .models import Draft, ReplyRefused, ReplyState
from .store import ReplyStore

__all__ = [
    "Draft",
    "RepliesConfig",
    "ReplyDesk",
    "ReplyGate",
    "ReplyProposal",
    "ReplyRecords",
    "ReplyRefused",
    "ReplyRules",
    "ReplyState",
    "ReplyStore",
    "load_replies_config",
]
