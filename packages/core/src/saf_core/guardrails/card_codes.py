"""A card number next to other digits, and the security number that belongs to it (issue #161).

"4111 1111 1111 1111 123" has 19 digits, and read as one number it is no card. So the shapes in
which people write a card are also read alone, whatever digits stand beside them. The first digits
of the card schemes and the check sum keep most rows of numbers out.

Every pattern looks at a bounded number of characters, so it stays linear on hostile text (#58).
"""

from __future__ import annotations

import re
from collections.abc import Callable

from .split_numbers import ISSUER

CARD = "[REDACTED:CARD]"
#: Its own marker, so that masking twice does not go on to the next number of a list.
CODE = "[REDACTED:CARD_CODE]"

#: 4-4-4-4, 4-6-5 and 4-6-4. In a lookahead, because a row of numbers can hold a card that starts at
#: its second group.
_SEP = "[ -]{0,2}"
_SHAPE = re.compile(
    r"(?<!\d)(?<!\d[.,-])"
    rf"(?=(\d{{4}}{_SEP}(?:\d{{4}}{_SEP}\d{{4}}{_SEP}\d{{4}}|\d{{6}}{_SEP}\d{{4,5}}))(?!\d|[.,]\d))"
)
_GAP = r"[ \t,;:#|/()-]{1,3}"
_LINE = r"[ \t]{0,3}\r?\n[ \t>]{0,6}"
_EXP = r"(?:(?i:exp(?:iry|ires)?)\W{1,3})?(?:0[1-9]|1[0-2])"
_EXPIRY = rf"{_EXP}(?: ?[/.-] ?| )?(?:20)?\d\d"
_WITH_SLASH = rf"{_EXP} ?/ ?(?:20)?\d\d"
_NO_ROW = r"(?!\d|[ \t.,:/-]\d)"  # not a decimal, a date, a time or one of several numbers
_AFTER_CARD = re.compile(
    r"(\[REDACTED:CARD\](?:"
    # Behind the card. When a line break splits the card, the break stands behind the marker.
    rf"(?:\r?\n(?=[ \t,;:#|/()-]))?{_GAP}(?:{_EXPIRY}{_GAP})?(?:(?i:code)\W{{1,3}})?"
    rf"(?=\d{{3,4}}(?:{_NO_ROW}|{_GAP}{_EXPIRY}{_NO_ROW}))"
    # Alone on the next line, behind the expiry date there, or on the line after it; not in a
    # column of numbers.
    rf"|(?:\r?\n(?=\r?\n))?{_LINE}(?:{_EXPIRY}{_LINE}|{_WITH_SLASH}(?!/){_GAP})?"
    rf"(?=\d{{3,4}}(?:{_GAP}{_WITH_SLASH}{_NO_ROW}"
    rf"|[ \t]{{0,3}}(?:\Z|\r?\n(?:[ \t>]{{0,6}}{_EXPIRY}{_NO_ROW}|(?![ \t>]{{0,6}}\d)))))"
    r"))\d{3,4}"
)
_IS = r"(?:\W{1,3}(?:is|ist|code|number|nr|no)\b){0,2}\W{0,3}"
#: These words name nothing else, so the number is hidden without a card in the text too.
_NAMED = re.compile(rf"(\b(?:cvc|cvv|cvn)2?{_IS})\d{{3,4}}(?!\d)", re.I)
_NAMED_WITH_CARD = re.compile(
    r"(\b(?:security[ -](?:code|number)|sicherheits(?:code|nummer)"
    rf"|(?:karten)?pr\u00fcf(?:ziffer|nummer)){_IS})\d{{3,4}}(?!\d)",
    re.I,
)


def mask_cards(luhn_ok: Callable[[str], bool]) -> Callable[[str], str]:
    def apply(text: str) -> str:
        kept: list[str] = []
        done = 0
        for match in _SHAPE.finditer(text):
            digits = re.sub(r"\D", "", match.group(1))
            if not (ISSUER.fullmatch(digits) and luhn_ok(digits)):
                continue
            if match.start() >= done:
                kept += [text[done : match.start()], CARD]
            # Else it overlaps the one before; nobody knows which is the card, so both are hidden.
            done = match.end(1)
        return "".join([*kept, text[done:]])

    return apply


def mask_codes(text: str) -> str:
    text = _NAMED.sub(rf"\1{CODE}", text)
    if CARD not in text:
        return text
    return _AFTER_CARD.sub(rf"\1{CODE}", _NAMED_WITH_CARD.sub(rf"\1{CODE}", text))
