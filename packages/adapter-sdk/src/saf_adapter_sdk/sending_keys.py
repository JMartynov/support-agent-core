"""Optional port (API 1.4): which environment variables hold a key that sends or changes something.

Customer replies and field changes happen only after a person approved them, in the approver's
process. The key for them must never be where a model works (ADR-013). Only the adapter knows the
variables' names, because its settings can rename them.
"""

from __future__ import annotations

import re
from typing import Protocol, runtime_checkable

from .metadata_changes import MetadataChangeAdapter
from .replies import CustomerReplyAdapter

VARIABLE_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


def are_variable_names(names: object) -> bool:
    """Whether an answer of ``sending_key_variables`` can be used, and shown in a message: a
    faulty adapter could return the key itself, or a text whose letters look like names."""
    return type(names) is tuple and all(
        type(name) is str and VARIABLE_NAME.fullmatch(name) for name in names
    )


@runtime_checkable
class SendingKeyVariables(Protocol):
    """Required (CONF-27) for every adapter that :func:`can_act`."""

    def sending_key_variables(self) -> tuple[str, ...]:
        """The names as configured, and the default names if the settings rename them; also while
        replies and changes are switched off. Never a value, no request, no look into the
        environment."""
        ...


def can_act(adapter: object) -> bool:
    """Whether the adapter has the methods to send a reply or apply a change. Its capabilities do
    not count: they can need the network, and be off while the key is there."""
    return isinstance(adapter, CustomerReplyAdapter | MetadataChangeAdapter)
