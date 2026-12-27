"""Words near login data that look like a value, but are none (issue #88): names the tenant has
listed, and the number after "port".

A name counts only as exactly these words, standing alone, and only where no password can stand:
not directly after "the password" and not before "as the password". It never makes a text clean; the
person is still asked about the passage.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator

from .allowed_wording import LOGIN_DATA, NAMES_LOGIN_DATA

Span = tuple[int, int]
_PORT = re.compile(r"(?<!\S)port (?:number )?(\d{1,5})(?=[.,;:!?)]?(?:\s|$))", re.I)
_HIGHEST_PORT = 65_535
_ENDS = re.compile(r"[.,;:!?)]?(?:\s|$)")
#: The place of a value: "the password <here>", "the password is <here>".
_AFTER_LOGIN_DATA = re.compile(
    rf"\b{LOGIN_DATA}\s?(?:is|are|was|to|into|[:=])?\s?(?:now |the )?$", re.I
)
#: "<here> is the password", "<here> as your password".
_BEFORE_LOGIN_DATA = re.compile(
    rf"\s(?:is|as|for) (?:(?:the|your|a|an|my|our) )?(?:new )?{LOGIN_DATA}\b", re.I
)
#: Longer than any wording that ``_AFTER_LOGIN_DATA`` knows.
_BACK = 60


_NAME = re.compile(
    r"(?=.{2,40}\Z)(?=.{0,39}[A-Za-z])[A-Za-z0-9]{1,40}(?:[ .+-][A-Za-z0-9]{1,40}){0,5}"
)


def plain_name(name: str) -> str:
    """A name from the configuration: a few plain words, none of them about login data."""
    if not _NAME.fullmatch(name) or NAMES_LOGIN_DATA.search(name):
        raise ValueError("a harmless name is 2 to 40 plain characters without words for login data")
    return name


def _names(text: str, names: Collection[str]) -> Iterator[Span]:
    for name in names:
        at = text.find(name)
        while at >= 0:
            end = at + len(name)
            before = text[max(0, at - 1) : at]
            if not before.strip() and _ENDS.match(text, end):
                yield at, end
            at = text.find(name, end)


def _ports(text: str) -> Iterator[Span]:
    for match in _PORT.finditer(text):
        if int(match.group(1)) <= _HIGHEST_PORT:
            yield match.span()


def _stands_for_a_value(text: str, span: Span) -> bool:
    start, end = span
    before = text[max(0, start - _BACK) : start]
    return bool(_AFTER_LOGIN_DATA.search(before) or _BEFORE_LOGIN_DATA.match(text, end))


def _with_end(text: str, span: Span) -> Span:
    """With the full stop or comma after it, which the shape of a value may include."""
    start, end = span
    mark = _ENDS.match(text, end)
    return start, end + len(mark.group(0).rstrip()) if mark else end


def harmless_spans(text: str, names: Collection[str]) -> list[Span]:
    """Where a listed name or a port number stands in ``text`` (one line)."""
    found = [*_names(text, names), *_ports(text)]
    return [_with_end(text, span) for span in found if not _stands_for_a_value(text, span)]
