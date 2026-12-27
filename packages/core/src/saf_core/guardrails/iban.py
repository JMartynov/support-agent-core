"""International bank account numbers (issue #76).

A country code alone is no evidence: ids, hashes and licence keys start with two letters too. So a
number counts only with the length of its country, the usual way to write it, and correct check
digits (ISO 7064, mod 97). One line break inside it is allowed and stays in the text.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

_LENGTHS = {
    15: "NO",
    16: "BE",
    18: "DK FI FK FO GL NL SD",
    19: "MK SI",
    20: "AT BA EE KZ LT LU MN XK",
    21: "CH HR LI LV",
    22: "BG BH CR DE GB GE IE ME RS VA",
    23: "AE GI IL IQ OM SO TL",
    24: "AD CZ ES MD PK RO SA SE SK TN VG",
    25: "AO CV GW LY MZ PT ST",
    26: "DZ IR IS TR",
    27: "BI CF CG CM DJ FR GA GQ GR IT KM MC MG MR SM TD",
    28: "AL AZ BF BJ BY CI CY DO GT HN HU LB MA ML NE NI PL SN SV TG",
    29: "BR EG PS QA UA",
    30: "JO KW MU YE",
    31: "MT SC",
    32: "LC",
    33: "RU",
}
_LENGTH = {country: size for size, some in _LENGTHS.items() for country in some.split()}

_START = re.compile(r"(?<!\w)[A-Za-z]{2}\d\d")
#: One more character of the number, after nothing, a space, a dash or a line break.
_NEXT = re.compile(
    r"(?:(?P<gap>[ \u00a0\u202f-])?|[ \t]{0,3}(?P<line_break>\r\n|[\n\r\u2028\u2029])[ \t>]{0,6})"
    r"(?P<char>[A-Za-z0-9])"
)
#: In one piece, in groups of four, or digits in groups of any size. With dashes only groups of
#: four: ids and licence keys are written with dashes too.
_SHAPE = re.compile(r"\w+|(?:\w{4} )+\w{1,4}|\w{4}(?: ?\d)+|(?:\w{4}-)+\w{1,4}")
_MARKER = "[REDACTED:IBAN]"


def mask_ibans(text: str) -> str:
    kept: list[str] = []
    done = 0
    for start in _START.finditer(text):
        found = _iban_at(text, start) if start.start() >= done else None
        if found:
            end, line_break = found
            kept += [text[done : start.start()], _MARKER, line_break]
            done = end
    return "".join([*kept, text[done:]])


def _iban_at(text: str, start: re.Match[str]) -> tuple[int, str] | None:
    """The end of the number that starts here, and the line break inside it."""
    size = _LENGTH.get(start.group()[:2].upper())
    if size is None:
        return None
    steps = list(_steps(text, start.end(), size - 4))
    breaks = [step["line_break"] for step in steps if step["line_break"]]
    if len(steps) < size - 4 or len(breaks) > 1:
        return None
    end = steps[-1].end()
    written = start.group() + "".join(map(_with_gap, steps))
    if not _stands_alone(text, start.start(), end, written) or not _is_iban(written):
        return None
    return end, "".join(breaks)


def _stands_alone(text: str, begin: int, end: int, written: str) -> bool:
    """Not the beginning of a longer id and, with dashes, not its middle."""
    if re.match(r"\w|-\w", text[end : end + 2]):
        return False
    before = text[max(0, begin - 5) : begin]
    return "-" not in written or not re.search(r"\w-\Z", before) or before.lower() == "iban-"


def _steps(text: str, end: int, count: int) -> Iterator[re.Match[str]]:
    for _ in range(count):
        step = _NEXT.match(text, end)
        if step is None:
            return
        yield step
        end = step.end()


def _with_gap(step: re.Match[str]) -> str:
    gap = "\n" if step["line_break"] else "-" if step["gap"] == "-" else " " if step["gap"] else ""
    return f"{gap}{step['char']}"


def _is_iban(written: str) -> bool:
    shapes = (written.replace("\n", glue) for glue in ("", " "))
    if not any(map(_SHAPE.fullmatch, shapes)):
        return False
    plain = re.sub(r"[\s-]", "", written).upper()
    return int("".join(str(int(char, 36)) for char in plain[4:] + plain[:4])) % 97 == 1
