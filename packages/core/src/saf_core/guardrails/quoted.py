"""What the header lines of forwarded and quoted mails say (issue #179).

``normalize`` leaves them out, so the rules do not read them in a message."""

from __future__ import annotations

import re
from collections.abc import Iterator

from saf_adapter_sdk import CanonicalTicketBundle

from .decoding import left_out, rule_text
from .pii_strip import strip_pii

#: Before a subject that is only a heading ("Password reset") the rules would not see one.
_LABEL = re.compile(r"^subject\s*+:\s*+(?:(?:re|fwd?)\s*+:\s*+)*+", re.I | re.M)


def _with_header(body: str) -> Iterator[str]:
    yield _LABEL.sub("", left_out(body))
    yield rule_text(body)


def quoted_text(whole: CanonicalTicketBundle) -> str:
    """The customer's text again, masked, each message after its left-out header lines; "" when
    none were left out. The caller looks for more stop topics in it, so it can only add a reason
    for a person. The header alone is not enough: "Subject: My account" and "Please delete it"
    are one request.

    ``whole``: as ``for_rules`` returns it."""
    bodies = [e.body for e in whole.entries if e.kind == "client" and not e.is_agent_action]
    if not any(map(left_out, bodies)):
        return ""
    texts = [rule_text(whole.subject), *(t for body in bodies for t in _with_header(body) if t)]
    return strip_pii("\n".join(texts)).text
