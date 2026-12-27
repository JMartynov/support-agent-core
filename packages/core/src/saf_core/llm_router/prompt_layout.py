"""Prompt layout for prefix caching (T-14 FR-14-03, invariant 11).

``build_prompt(static_parts, dynamic)`` puts the static system prefix (instructions, JSON schemas,
policies) first and the dynamic tail (evidence, ``ref_time``, ``ticket_id``, the untrusted ticket
body in its XML boundary) strictly last. The static prefix comes from configuration only; as a
defence it is refused when it contains the run's ``ref_time``, its ``ticket_id``, an e-mail address
or a value the caller marks as sensitive, so per-ticket data can never end up in the
cached prefix. ``static_prefix_hash`` (SHA-256 of the prefix) is identical byte for byte for the
same static parts and is safe for telemetry (Zero-PII).
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from saf_adapter_sdk.email_address import DOMAIN, NAME, UNUSUAL

from ..guardrails.prompt_boundary import wrap_untrusted

PREFIX_SEPARATOR = "\n\n"
#: Ticket ids shorter than this are not searched for (e.g. "42" may occur in a schema).
MIN_TICKET_ID_LEN = 6
#: An address needs an alphabetic top-level domain: ``mongosh@2.1.0`` is a version, not an e-mail.
#: The last part may have letters of any script (issue #199). A host name with "_" counts here.
_LAST_PART = r"(?:[A-Za-z]{2,}\b|(?=[A-Za-z]*[^\W\d_A-Za-z])[^\W\d_]{2,}(?![A-Za-z0-9_]))"
_PLAIN = rf"(?<![\w.+-])[\w.+-]++@[\w-]+(?:\.[\w-]+)*\.{_LAST_PART}"
#: With combining marks, a script without spaces or a wide "@": read as the masking reads it.
_EMAIL = re.compile(rf"{_PLAIN}|(?<!{NAME})(?=\S{{0,320}}?{UNUSUAL}){NAME}++{DOMAIN}")


class PrefixLeakError(ValueError):
    """Per-ticket data was found in the static (cached) prompt prefix."""


@dataclass(frozen=True)
class DynamicParts:
    """The per-ticket tail. ``sections`` (evidence, facts, feedback) come before ``ref_time``
    and ``ticket_id``; the untrusted body is always the very last part."""

    ref_time: datetime
    ticket_id: str
    ticket_body: str  # normalised and PII-stripped; wrapped in its XML boundary here
    sections: Sequence[str] = ()
    sensitive_values: Sequence[str] = ()  # host hook; the core passes none (no names known)

    def render(self) -> str:
        parts = [*self.sections]
        parts.append(f"ref_time: {self.ref_time.isoformat()}")
        parts.append(f"ticket_id: {self.ticket_id}")
        parts.append(wrap_untrusted(self.ticket_body))
        return PREFIX_SEPARATOR.join(parts)


@dataclass(frozen=True)
class PromptLayout:
    static_parts: tuple[str, ...]
    dynamic_tail: str
    static_prefix_hash: str

    @property
    def static_prefix(self) -> str:
        return PREFIX_SEPARATOR.join(self.static_parts)


def static_prefix_hash(static_parts: Iterable[str]) -> str:
    """SHA-256 (hex) of the static prefix exactly as it is sent."""
    return hashlib.sha256(PREFIX_SEPARATOR.join(static_parts).encode("utf-8")).hexdigest()


def check_static_parts(static_parts: Iterable[str]) -> None:
    """Refuse an e-mail address in the static prefix (checked once at start-up too)."""
    if any(_EMAIL.search(part) for part in static_parts):
        raise PrefixLeakError("the static prompt prefix contains an e-mail address")


def _leaks(prefix: str, dynamic: DynamicParts) -> list[str]:
    found = []
    if dynamic.ref_time.isoformat() in prefix:
        found.append("ref_time")
    ticket_id = dynamic.ticket_id
    if len(ticket_id) >= MIN_TICKET_ID_LEN and re.search(rf"\b{re.escape(ticket_id)}\b", prefix):
        found.append("ticket_id")
    if any(v.strip() and v.strip() in prefix for v in dynamic.sensitive_values):
        found.append("sensitive_value")
    return found


def build_prompt(static_parts: Sequence[str], dynamic: DynamicParts) -> PromptLayout:
    """Static parts first, dynamic tail last; raises ``PrefixLeakError`` on a leak (the message
    names the kind of value only, never the value)."""
    parts = tuple(static_parts)
    check_static_parts(parts)
    leaks = _leaks(PREFIX_SEPARATOR.join(parts), dynamic)
    if leaks:
        raise PrefixLeakError("per-ticket data in the static prompt prefix: " + ", ".join(leaks))
    return PromptLayout(parts, dynamic.render(), static_prefix_hash(parts))
