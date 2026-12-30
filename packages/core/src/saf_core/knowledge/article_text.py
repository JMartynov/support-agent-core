"""What an article may look like: nothing in it that the engineer and the approver cannot see.

A character that shows nothing could carry an instruction past both of them, and past the rules that
look for instructions and personal data. So it is refused, not removed: nobody can know what the
text was meant to be. The price: joiners of some scripts, and an emoji with a variation selector.
"""

from __future__ import annotations

import re
import unicodedata

from ..replies.characters import MOST_NAMED, code_point

#: Every Unicode character with "Default_Ignorable_Code_Point" that is not in category C, and
#: characters that look blank.
_SHOWS_NOTHING = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
    "\U000e0000-\U000e0fff]"
)
_LINE_BREAK = re.compile("\r\n|[\r\x85\u2028\u2029]")


def with_line_breaks(text: str) -> str:
    """Every kind of line break as ``\\n``, and tabs as spaces: the approval screen shows no tab."""
    return _LINE_BREAK.sub("\n", text).replace("\t", "    ")


def _is_unseen(char: str) -> bool:
    if char in "\n\t":
        return False
    # C: control, format, surrogate, private and not assigned.
    return unicodedata.category(char).startswith("C") or bool(_SHOWS_NOTHING.match(char))


def unseen(text: str) -> str:
    """The codes of the characters that nobody sees, or an empty text."""
    found = list(dict.fromkeys(filter(_is_unseen, text)))
    more = len(found) - MOST_NAMED
    shown = ", ".join(map(code_point, found[:MOST_NAMED]))
    return f"{shown} and {more} more" if more > 0 else shown


def with_codes(text: str) -> str:
    """For the approval screen: ``<U+FE0F>`` in place of each such character."""
    return "".join(f"<U+{ord(c):04X}>" if _is_unseen(c) else c for c in text)
