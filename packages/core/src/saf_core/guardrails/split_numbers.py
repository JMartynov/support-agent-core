"""Card and phone numbers that one line break splits in two (issue #67).

``pii_strip`` finds numbers on one line. This looks at the digits right before and right after each
line break, a bounded number of characters, so it stays linear on hostile text (issue #58). The
line break stays, only the digits are masked. A number over three or more lines is not found.

Lists of addresses, tables and logs also have digits on both sides of a line break. So only the
shapes in which people write a card or a phone number count, and a number with a dot never does.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from itertools import product
from typing import NamedTuple

_BREAK = re.compile(r"\r\n|[\n\r\v\f\x85\u2028\u2029]")
_WINDOW = 40  # characters on each side; longer than any card or phone number
#: A number with a country code and this many digits is complete; the next line is another matter.
_COMPLETE = 11
#: The number characters that end a line, and those that start one (also in a quoted mail).
_TAIL = re.compile(r"(?<![\d ().+\t-])[\d ().+\t-]++\Z")
_FIRST = re.compile(r"[+(]?\d")
#: The expiry date of a card ("12/27") is not a part of its number.
_HEAD = re.compile(
    r"[ \t>]{0,6}+([(-]?\d(?:(?! (?:0[1-9]|1[0-2])/\d\d)[ ().-]{0,2}+\d)*+)"
    # "/123" and ": 123" are security numbers (issue #161); "/12/2026" is a date, ": ready" a log.
    r"(?!\w|:(?! {1,2}(?:\d{3,4}(?!\d)|(?:0[1-9]|1[0-2])/\d\d|"
    r"(?i:cv[cvn]|code\b|exp(?:iry|ires)?\b|security|sicherheits|(?:karten)?pr\u00fcf)))"
    r"|/(?!\d{3,4}(?![\d/]))|,\d)"
)
#: Before a number: the rest of a word, a path, a time ("10:22:33") or a decimal ("3,14").
_ATTACHED = re.compile(r"[\w/]\Z|\d[:,]\Z")
#: A line that starts with a date (a log), an address or a decimal does not continue a phone number.
_NO_PHONE = re.compile(
    r"(?:19|20)\d\d[-./ ]\d\d?[-./ ]\d\d?|\d\d?[-./]\d\d?[-./](?:19|20)\d\d|\d{1,9}\.\d"
)
#: 13 to 19 digits in one run, 4-4-4-n (up to 19 digits) or 4-6-5, with one kind of separator. One
#: more group of four digits before or after it means a table, unless it is an expiry date
#: from 2020 to 2049; with every year, one of eight numbers would be a date.
#: Three digits behind it can be the security number of the card (issue #161).
_CARD = tuple(
    re.compile(
        rf"(?<![\d.])(?<!\d\d\d\d[ -]){shape}(?!\.?\d)"
        r"(?![ -](?!(?:0[1-9]|1[0-2])[2-4]\d)\d{4}(?!\d)|-\d{5})"
    )
    for shape in (
        r"\d{13,19}",
        r"\d{4}([ -])\d{4}\1\d{4}\1\d{1,4}",
        r"\d{4}([ -])\d{4}\1\d{4}\1\d{4}\1\d{1,3}",
    )
) + (re.compile(r"(?<![\d.])\d{4}([ -])\d{6}\1\d{5}(?!\.?\d)"),)  # no table looks like this
#: First digits and lengths of the card schemes.
ISSUER = re.compile(
    r"4(?:\d{12}|\d{15}|\d{18})|(?:5[1-5]|2[2-7])\d{14}|3[47]\d{13}|3[0689]\d{12,17}"
    r"|(?:35|5[06-9]|6\d)\d{14,17}"
)
#: "+" and a country code, or the North American form; no dots, so no decimals or addresses.
_PHONE = re.compile(r"\+[1-9][\d ()-]{6,}|\(?[2-9]\d\d\)?[ -][2-9]\d\d[ -]\d{4}")
#: A line with one number only, as in a column.
_ROW = re.compile(r"\A[ \t>]*+\d++[ \t]*+\Z")
_LONG_ROW = re.compile(r"\A[ \t>]*+\d{5,}+[ \t]*+\Z")
Finder = Callable[[str, str], tuple[int, int] | None]


def mask_split(text: str, marker: str, find: Finder) -> str:
    """``find`` gets the digits before and after a break and returns where the number starts in
    the first part and where it ends in the second."""
    kept: list[str] = []
    done = 0
    for line_break in _BREAK.finditer(text):
        begin, after = line_break.span()
        window = max(done, begin - _WINDOW)
        parts = _parts(text[window:begin], text[after : after + _WINDOW])
        found = find(parts.tail, parts.head) if parts else None
        if parts is None or found is None:
            continue
        kept += [text[done : window + parts.start + found[0]], marker]
        kept.append(text[window + parts.start + len(parts.tail) : after + parts.indent])
        done = after + parts.indent + found[1]
    return "".join([*kept, text[done:]])


class _Parts(NamedTuple):
    start: int  # of the tail, in the text before the break
    tail: str
    indent: int  # before the head, in the text behind the break
    head: str


def _parts(before: str, behind: str) -> _Parts | None:
    """The number characters on both sides of a break."""
    run, head = _TAIL.search(before), _HEAD.match(behind)
    first = _FIRST.search(before, run.start()) if run else None
    if first is None or head is None:
        return None
    if _ATTACHED.search(before[: first.start()]) or _in_column(before, behind):
        return None
    tail = before[first.start() :].rstrip(" \t.-(+")
    return _Parts(first.start(), tail, head.start(1), head.group(1))


def _in_column(before: str, behind: str) -> bool:
    """Both lines and one more line next to them hold one number each."""
    above, below = before.splitlines()[-2:], behind.splitlines()[:2]
    here = [*above[-1:], *below[:1]]
    beside = [*above[:-1], *below[1:]]
    return all(map(_ROW.match, here)) and any(map(_LONG_ROW.match, beside))


def _across(
    tail: str, head: str, patterns: Iterable[re.Pattern[str]]
) -> Iterator[tuple[int, int, str]]:
    """Matches over the break, with the start, the end and the text, for each way to join the two
    parts."""
    for glue, pattern in product(("", " ", "-"), patterns):
        for match in pattern.finditer(tail + glue + head):
            end = match.end() - len(tail) - len(glue)
            if match.start() < len(tail) and end > 0:
                yield match.start(), end, match.group()


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def find_card(luhn_ok: Callable[[str], bool]) -> Finder:
    def find(tail: str, head: str) -> tuple[int, int] | None:
        for start, end, text in _across(tail, head, _CARD):
            digits = _digits(text)
            if ISSUER.fullmatch(digits) and luhn_ok(digits):
                return start, end
        return None

    return find


def _complete(one_line: re.Pattern[str], tail: str) -> bool:
    """The first line holds the whole number."""
    whole = one_line.search(tail)
    if whole is None:
        return False
    return "+" not in whole.group() or len(_digits(whole.group())) >= _COMPLETE


def find_phone(one_line: re.Pattern[str]) -> Finder:
    """``one_line`` is the rule for a whole number on one line."""

    def find(tail: str, head: str) -> tuple[int, int] | None:
        if _NO_PHONE.match(head) or _complete(one_line, tail):
            return None
        for start, end, text in _across(tail, head, (one_line,)):
            if _PHONE.fullmatch(text) and _alone(tail[:start], head[end:], text):
                return start, end
        return None

    return find


def _alone(before: str, behind: str, number: str) -> bool:
    """A number without "+" between other numbers is a row of a table."""
    return number.startswith("+") or not _digits(before + behind)
