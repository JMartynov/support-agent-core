"""Masks e-mail addresses with letters of any script (issue #209). What an address looks like is
defined once, in ``saf_adapter_sdk.email_address``.
"""

from __future__ import annotations

import re

from saf_adapter_sdk.email_address import DOMAIN, EMAIL, JOINED, NAME

__all__ = ["EMAIL", "mask_emails"]

#: Group 2 is missing for a run of characters that is not an address; it is kept as it is.
_RUN = re.compile(rf"({NAME}++)({DOMAIN})?")
_JOINED_CHARACTER = re.compile(rf"[{JOINED}]")


def _masked(match: re.Match[str]) -> str:
    """A name that ends in Latin letters or digits begins after the joined words before it."""
    if match.group(2) is None:
        return match.group(0)
    name = match.group(1)
    last = max((m.end() for m in _JOINED_CHARACTER.finditer(name)), default=0)
    return (name[:last] if last < len(name) else "") + "[REDACTED:EMAIL]"


def mask_emails(text: str) -> str:
    return _RUN.sub(_masked, text)
