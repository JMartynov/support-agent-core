"""Known secrets of a test (made-up ones too) never appear in a prompt or a report."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import fields, is_dataclass, replace
from typing import Any, TypeVar

MASK = "[masked]"
T = TypeVar("T")


#: Signs of Markdown. In a secret they count: "reset password" is not the secret "reset_password".
_SIGNS = "*_`~\\>"
#: What a text can put between the characters of a secret: line breaks and invisible characters,
#: also written out as in JSON or HTML, and Markdown.
_UNSEEN = (
    r"[\s\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180e\u200b-\u200f\u202a-\u202e"
    r"\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\U000e0000-\U000e0fff*_`~\\>]"
)
_WRITTEN_OUT = (
    r"\\[nrtv]|\\u(?:000[9a-d]|00a[0d]|200[b-f]|202[8-9a-e]|206[0-9a-f]|feff)"
    r"|&(?:shy|nbsp|zwnj|zwj|\#[0-9]{1,7}|\#x[0-9a-f]{1,6});"
)
#: Both are tried: in the path C:\new the backslash and the "n" are no line break.
_FILLERS = (re.compile(f"{_WRITTEN_OUT}|{_UNSEEN}", re.IGNORECASE), re.compile(_UNSEEN))
_HYPHENS = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
#: A shorter secret is masked only as it is: loosely it would match ordinary words.
LOOSE_FROM = 6


def _same(text: str) -> str:
    """One kind of hyphen and lower case, with every character in its old place."""
    lower = (c.lower() for c in text.translate(_HYPHENS))
    return "".join(c if len(c) == 1 else c[0] for c in lower)


def _visible(text: str, filler: re.Pattern[str]) -> tuple[str, list[int]]:
    """The text without what can stand between, and where each character was."""
    kept: list[int] = []
    end = 0
    for found in filler.finditer(text):
        kept += range(end, found.start())
        end = found.end()
    kept += range(end, len(text))
    same = _same(text)
    return "".join(same[i] for i in kept), kept


def _signs(text: str) -> str:
    return "".join(c for c in text if c in _SIGNS)


def _in_order(wanted: str, text: str) -> bool:
    rest = iter(text)
    return all(sign in rest for sign in wanted)


def _loose(text: str, secret: str, filler: re.Pattern[str]) -> list[tuple[int, int]]:
    """Where the secret stands with something in between. No pattern over the whole
    secret, so nothing is tried in several ways. Only a secret of thousands of equal letters is slow
    in a text of the same letters."""
    core = secret.strip(_SIGNS + " \t\r\n")
    wanted, _ = _visible(core, filler)
    if len(core) < LOOSE_FROM or not wanted:
        return []
    shown, places = _visible(text, filler)
    found: list[tuple[int, int]] = []
    at = shown.find(wanted)
    while at >= 0:
        start, end = places[at], places[at + len(wanted) - 1] + 1
        right = _in_order(_signs(core), _signs(text[start:end]))
        found += [(start, end)] if right else []
        at = shown.find(wanted, at + (len(wanted) if right else 1))
    return found


def _mask_one(text: str, secret: str) -> str:
    case = re.IGNORECASE if len(secret) >= LOOSE_FROM else re.NOFLAG
    text = re.sub(re.escape(secret), lambda _: MASK, text, flags=case)
    parts: list[str] = []
    done = 0
    for start, end in sorted(
        place for filler in _FILLERS for place in _loose(text, secret, filler)
    ):
        if start >= done:
            parts += [text[done:start], MASK]
        done = max(done, end)
    return "".join([*parts, text[done:]])


def mask(text: str, secrets: Collection[str]) -> str:
    """Longest first: a secret that contains a shorter one is masked whole. Also in other letter
    case, broken over a line, or with Markdown, invisible characters or other hyphens inside; not
    when HTML tags stand inside, or when it is encoded, spelled out or given in part. A secret with
    a backslash, or with fewer than ``LOOSE_FROM`` characters between the signs at its ends, is
    surely found only as it is. Blanks alone are no secret."""
    for secret in sorted((s for s in secrets if s.strip()), key=len, reverse=True):
        text = _mask_one(text, secret)
    return text


def masked(value: T, secrets: Collection[str]) -> T:
    """A copy with the secrets masked in every text of lists, dictionaries and dataclasses."""
    copy: T = _masked(value, secrets)
    return copy


def _masked(value: Any, secrets: Collection[str]) -> Any:
    if isinstance(value, str):
        return mask(value, secrets)
    if isinstance(value, dict):
        return {_masked(k, secrets): _masked(v, secrets) for k, v in value.items()}
    if isinstance(value, list | tuple | frozenset):
        return type(value)(_masked(v, secrets) for v in value)
    return _masked_fields(value, secrets) if is_dataclass(value) else value


def _masked_fields(value: Any, secrets: Collection[str]) -> Any:
    changed = {f.name: _masked(getattr(value, f.name), secrets) for f in fields(value)}
    return replace(value, **changed)
