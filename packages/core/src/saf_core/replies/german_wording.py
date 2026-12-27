"""The wording rules for a German reply (issue #199). They run on every reply, next to the English
rules of ``content_rules`` and with the same labels, so what refuses an English text refuses a
German one. Patterns, not meaning: the engineer who approves the reply remains the control.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator

from .german_access_opened import opened
from .german_credentials import credentials
from .german_promises import promises_and_claims
from .german_protection import protections
from .german_text import Found
from .german_unfit import unfit


def german_findings(plain: str, names: Collection[str] = (), lines: str = "") -> Iterator[Found]:
    """``plain`` is folded and on one line, ``lines`` the same with its ``line_ends``;
    ``names`` are the tenant's harmless names."""
    yield from credentials(plain, names)
    yield from protections(plain)
    yield from opened(plain, lines)
    yield from promises_and_claims(plain)
    yield from unfit(plain, lines)
