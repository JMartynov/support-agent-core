"""Amounts of money in a text: find them, and tell whether two of them are the same.

A number is read whole, with all its separators: "1.500,00 EUR" is one amount, not "00 EUR". Two
amounts are equal when their currency and value are. The country of a number is never guessed:
"1.500" can be 1500 or 1.5, so such a number is the same only as itself.

Not checked: numbers without a currency, durations, percentages, and words such as "million".
"""

from __future__ import annotations

import re
from collections.abc import Iterator

#: Sign -> code. The signs of several currencies stay what they are.
SIGNS = {
    "$": "$", "€": "EUR", "£": "GBP", "¥": "¥", "₹": "INR", "₽": "RUB", "₩": "KRW", "₪": "ILS",
    "₺": "TRY", "₴": "UAH", "¢": "¢",
}  # fmt: skip
#: Read as written, in capitals only.
CODES = (
    "CHF", "JPY", "PLN", "SEK", "NOK", "DKK", "CZK", "HUF", "AUD", "CAD", "NZD", "INR", "BRL",
    "CNY", "UAH", "ILS", "ZAR",
)  # fmt: skip
#: Codes that are also words or names: a correct answer with "try 5 times" is no amount.
WORD_CODES = ("RON", "RUB", "TRY")
_WORDS = {"dollar": "$", "buck": "$", "euro": "EUR", "pound": "GBP"}
#: A sign that several currencies share is grounded by each of them, not the other way round.
_SHARED = {"$": {"USD", "AUD", "CAD", "NZD"}, "¥": {"JPY", "CNY"}}

_SIGN = f"[{''.join(SIGNS)}]"
_CODE = rf"(?:USD|EUR|GBP|(?-i:{'|'.join(CODES)}))"
_SPACE = " \u00a0\u2009\u202f"
#: At most five groups after a space: more is a row of numbers, and the time stays linear.
_NUMBER = (
    rf"(?:\d{{1,3}}(?:[{_SPACE}]\d{{3}}){{1,4}}+(?!\d)(?:[.,]\d++)?+"
    r"|\d++(?:[.,'’]\d++)*+)"
)
_BEFORE = rf"(?P<before>{_SIGN}|\b{_CODE})\s?(?P<first>{_NUMBER})"
_AFTER = (
    rf"(?<!\d)(?<!\d[.,'’])(?P<last>{_NUMBER})[.,]*+[-–—]*+\s?"
    rf"(?P<after>[{''.join(SIGNS).replace('$', '')}]|\$(?!\w)"
    rf"|(?:{_CODE}|dollars?|bucks|euros?|pounds?)\b)"
)
AMOUNT = re.compile(f"{_BEFORE}|{_AFTER}", re.I)
#: Also the codes that are words, in any letter case: for texts that may hold no amount at all.
ANY_AMOUNT = re.compile(
    rf"{_SIGN}\s?\d|\d\s?{_SIGN}"
    rf"|\b(?:{'|'.join(CODES + WORD_CODES)})\s?\d|\d\s?(?:{'|'.join(CODES + WORD_CODES)})\b",
    re.I,
)
_SPACES = re.compile(f"[{_SPACE}]")
_NO_DIGIT = re.compile(r"\D")
_GROUPS = re.compile(r"\d{1,3}(?:([.,'’])\d{3})(?:\1\d{3})*")


def _currency(text: str) -> str:
    word = text.lower().removesuffix("s")
    return SIGNS.get(text) or _WORDS.get(word) or text.upper()


def _plain(whole: str) -> str | None:
    """The digits without the separators of thousands; ``None`` when they are not in groups."""
    if whole.isdigit():
        return whole
    return _NO_DIGIT.sub("", whole) if _GROUPS.fullmatch(whole) else None


def _value(number: str) -> str:
    """The same text for the same value, or the number as written when it can mean two things."""
    spaced = any(s in number for s in _SPACE)
    text = _SPACES.sub("", number)
    at = max(text.rfind("."), text.rfind(","))
    whole, rest = (text[:at], text[at + 1 :]) if at >= 0 else (text, "")
    if at >= 0 and len(rest) > 2 and not spaced and "'" not in whole and "’" not in whole:
        # three digits: thousands or decimals. Only "1.500.000" says which.
        groups = _GROUPS.fullmatch(text)
        if not groups or text.count(groups[1]) < 2:
            return f"as written {text}"
        whole, rest = text, ""
    digits = _plain(whole)
    if digits is None:
        return f"as written {text}"
    cents = rest.rstrip("0")
    return f"{digits.lstrip('0') or '0'}{'.' if cents else ''}{cents}"


def key(amount: str) -> tuple[str, str] | None:
    """``(currency, value)`` of a text that is one amount; ``None`` for everything else."""
    match = AMOUNT.fullmatch(amount)
    return _key(match) if match else None


def _key(match: re.Match[str]) -> tuple[str, str]:
    if match["before"]:
        return _currency(match["before"]), _value(match["first"])
    return _currency(match["after"]), _value(match["last"])


def keys_in(text: str) -> Iterator[tuple[str, str]]:
    """Every amount of the evidence, also under the sign that its currency shares."""
    for match in AMOUNT.finditer(text):
        currency, value = _key(match)
        yield currency, value
        yield from ((sign, value) for sign, codes in _SHARED.items() if currency in codes)
