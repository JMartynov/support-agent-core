"""Unusual gaps inside a number (issue #154): "4111&nbsp;1111", thin spaces, typographic dashes.

The masking knows a plain space and "-". A person who reads the number sees no difference, so here
such a gap becomes a plain one. ``pii_strip`` uses the result only when it finds more in it.
"""

from __future__ import annotations

import html
import re

_SPACE = "\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000"
_NOTHING = "\u00ad\u034f\u180e\u200b-\u200f\u2060-\u2064\ufe00-\ufe0f\ufeff"
_DASH = "\u2010-\u2015\u2212\uff0d"
#: "&nbsp;", "&#160;", "&#xA0;", also encoded again ("&amp;nbsp;"); browsers accept "&nbsp" too.
_REFERENCE = (
    r"&(?:amp;){0,3}(?:nbsp;?|(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,30});)"
)
#: Capital letters are part of an IBAN, brackets of a phone number. Behind a word, a colon or the
#: marker of a card, the security number of the card can follow (issue #161). But not behind "nbsp":
#: a run of "&nbsp" would be read again from each of them (issue #58).
_GAP = re.compile(
    rf"(?<=[0-9A-Za-z):\]])(?<!nbsp)(?:[ \t{_SPACE}{_NOTHING}{_DASH}]|{_REFERENCE})++(?=[0-9A-Z(])"
)
_INVISIBLE = re.compile(f"[{_NOTHING}]")
_ANY_DASH = re.compile(f"[{_DASH}]")


def with_plain_gaps(text: str) -> str:
    return _GAP.sub(_plain, text)


def _plain(gap: re.Match[str]) -> str:
    written = gap[0]
    if not written.strip(" \t"):
        return written  # columns of a table stay columns
    seen = written
    for _ in range(4):
        seen = html.unescape(seen)
    seen = _ANY_DASH.sub("-", _INVISIBLE.sub("", seen))
    if seen.strip():
        return seen if seen == "-" else written
    return " " if seen else ""
