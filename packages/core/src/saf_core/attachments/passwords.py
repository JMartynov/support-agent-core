"""Which passwords the lines of a file hold (H-13): what must not be repeated in a ticket.

Narrow on purpose. An ordinary word taken for a password would disturb every later note, so a value
counts only directly behind its name or in the login of a link, and only when it looks like one.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_ASSIGNED = re.compile(
    r"(?:(?i:password|passwort|passwd|secret|token|api_?key)|(?<![A-Za-z])(?i:key)|(?<=[a-z])Key)"
    r"[\"'\\]{0,3}\s{0,3}[:=]\s{0,3}"
    r"(?:\\?[\"']([^\"'\\\s]{8,200})|([^\s\"'\\,;&<>{}()\[\]]{8,200}))"
)
_LOGIN = re.compile(r"://[^\s/:@]{0,200}:([^\s/]{8,200})@")
#: ``<hidden>``, ``${DB_PASSWORD1}``, ``%s``; a date; a server with its port.
_NOT_ONE = re.compile(r"[<\[{$%*(]|\d{4}-\d\d-\d\d|[\w.-]{1,200}:\d{2,5}$")


def _looks_like_one(value: str) -> bool:
    both = any(c.isalpha() for c in value) and any(c.isdigit() for c in value)
    return both and len(value) >= 8 and _NOT_ONE.match(value) is None


def passwords_in(lines: Sequence[str]) -> tuple[str, ...]:
    """Every value of every line, each once."""
    found = [
        match.group(match.lastindex or 0).rstrip(".:!?")
        for line in lines
        for pattern in (_ASSIGNED, _LOGIN)
        for match in pattern.finditer(line)
    ]
    return tuple(dict.fromkeys(value for value in found if _looks_like_one(value)))
