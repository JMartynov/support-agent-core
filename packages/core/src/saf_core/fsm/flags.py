"""Configured labels on top of the built-in flags (names only, never values: Zero-PII).

- ``acl_filtered``: the ticket's ACL scope is outside the agent's scopes (knowledge was filtered
  and the run paused).
- ``topic_flags``: a policy file may attach review labels to a topic.
- Customer-context facts whose value is ``"true"`` and whose key is a short snake_case name
  (set by the adapter's context provider) become labels as well.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from saf_adapter_sdk import CanonicalCustomerContext

_FLAG_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}")
_BUILT_IN = frozenset({"is_vip"})


def customer_flags(customer: CanonicalCustomerContext | None) -> list[str]:
    facts = customer.facts if customer else {}
    return [
        key
        for key, value in facts.items()
        if str(value).lower() == "true" and _FLAG_NAME.fullmatch(key) and key not in _BUILT_IN
    ]


def configured_flags(
    topics: Sequence[str | None], acl_mismatch: bool, topic_flags: Mapping[str, Sequence[str]]
) -> list[str]:
    """``topics``: the triaged topic and every detected stop topic."""
    flags = ["acl_filtered"] if acl_mismatch else []
    for topic in topics:
        flags += [f for f in topic_flags.get(topic or "", ()) if _FLAG_NAME.fullmatch(f)]
    return flags
