"""Hostile texts for a regular expression, derived from its own structure (issue #58).

A backtracking search is slow when many starting points, or many ways to split a repeat, read the
same characters again. For every repeat in the pattern this builds texts that reach the repeat and
then feed it: the characters it accepts (alone and in pairs, so that word boundaries occur), the
beginning of the pattern again and again, and two repeats one after the other. The text ends with a
character that lets the match fail.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from functools import cache
from importlib import import_module
from itertools import pairwise, takewhile
from typing import Any

_parser: Any = import_module("re._parser")
_c: Any = import_module("re._constants")
_REPEATS = (_c.MAX_REPEAT, _c.MIN_REPEAT, _c.POSSESSIVE_REPEAT)
_CANDIDATES = "a1A -.,_/@\"<\n:=!()[]>;'+$%&#*?\\^{}|~\t\u00e9\u200b\u2013\u20ac"
_END = "\x00"
Seq = Sequence[tuple[Any, Any]]


@dataclass(frozen=True)
class Hostile:
    """``start`` once, then ``unit`` (and ``second``) repeated up to the wanted length."""

    start: str
    unit: str
    second: str = ""

    def text(self, size: int) -> str:
        room = size - len(self.start)
        if not self.second:
            return self.start + self.unit * max(1, room // len(self.unit)) + _END
        half = room // 2
        first = self.unit * max(1, half // len(self.unit))
        return self.start + first + self.second * max(1, half // len(self.second)) + _END


def _set_source(items: Seq) -> str:
    classes = {
        _c.CATEGORY_DIGIT: r"\d",
        _c.CATEGORY_NOT_DIGIT: r"\D",
        _c.CATEGORY_SPACE: r"\s",
        _c.CATEGORY_NOT_SPACE: r"\S",
        _c.CATEGORY_WORD: r"\w",
        _c.CATEGORY_NOT_WORD: r"\W",
    }
    source = ""
    for code, value in items:
        if code is _c.NEGATE:
            source += "^"
        elif code is _c.LITERAL:
            source += re.escape(chr(value))
        elif code is _c.RANGE:
            source += f"{re.escape(chr(value[0]))}-{re.escape(chr(value[1]))}"
        else:
            source += classes[value]
    return f"[{source}]"


def _accepted(items: Seq) -> list[str]:
    literals = "".join(chr(v) for code, v in items if code is _c.LITERAL)
    return _members(_set_source(items), _CANDIDATES + literals)


@cache
def _members(source: str, candidates: str) -> list[str]:
    accepts = re.compile(source).fullmatch
    return [c for c in dict.fromkeys(candidates) if accepts(c)]


_INNER: dict[Any, Callable[[Any], list[Seq]]] = {
    **dict.fromkeys(_REPEATS, lambda value: [value[2]]),
    **dict.fromkeys((_c.ASSERT, _c.ASSERT_NOT), lambda value: [value[1]]),
    _c.BRANCH: lambda value: list(value[1]),
    _c.SUBPATTERN: lambda value: [value[-1]],
    _c.ATOMIC_GROUP: lambda value: [value],
}
_SAMPLE: dict[Any, Callable[[Any], str]] = {
    **dict.fromkeys(_REPEATS, lambda value: sample(value[2]) * int(value[0])),
    _c.LITERAL: chr,
    _c.NOT_LITERAL: lambda value: "a" if value != ord("a") else "b",
    _c.ANY: lambda value: "a",
    _c.IN: lambda value: (_accepted(value) or [""])[0],
    _c.BRANCH: lambda value: sample(value[1][0]),
    _c.SUBPATTERN: lambda value: sample(value[-1]),
    _c.ATOMIC_GROUP: lambda value: sample(value),
}


def _inner(code: Any, value: Any) -> list[Seq]:
    return _INNER[code](value) if code in _INNER else []


def _sample_node(code: Any, value: Any) -> str:
    return _SAMPLE[code](value) if code in _SAMPLE else ""


def sample(seq: Seq) -> str:
    """A short text that the sequence matches (look-arounds and back references ignored)."""
    return "".join(_sample_node(code, value) for code, value in seq)


def _units(body: Seq) -> list[str]:
    units = [sample(body) or "a"]
    if len(body) == 1 and body[0][0] is _c.IN:
        chars = _accepted(body[0][1])[:9]
        units += chars + [a + b for a in chars for b in chars if a != b]
    elif len(body) == 1 and body[0][0] in (_c.ANY, _c.NOT_LITERAL):
        units += ["a", " ", "a ", "<", "-"]
    return list(dict.fromkeys(units))


def _repeats(seq: Seq, before: str = "") -> Iterator[tuple[str, list[str]]]:
    """Every repeat with a text that leads to it and the units that feed it."""
    for code, value in seq:
        if code in _REPEATS and value[1] > 1:
            yield before, _units(value[2])
        for inner in _inner(code, value):
            yield from _repeats(inner, before)
        before += _sample_node(code, value)


def _for_repeat(before: str, units: list[str]) -> Iterator[Hostile]:
    for unit in units:
        yield Hostile(before, unit)
        yield Hostile("", unit)
        yield Hostile("", before + unit)
    for unit in units[:4]:
        yield from (Hostile("", before + unit + gap) for gap in " \n-.,")
        for second in units[:6]:
            yield Hostile(before, unit, second)
            yield Hostile("", before + unit, second)
    if before:
        yield from (Hostile("", before + gap) for gap in ("", " "))
        yield Hostile("", before, units[0])
    yield from (Hostile("", before[cut:] + units[0]) for cut in range(1, min(len(before), 25)))


def hostile_texts(pattern: re.Pattern[str]) -> list[Hostile]:
    seq = list(_parser.parse(pattern.pattern, pattern.flags))
    repeats = list(_repeats(seq))
    found = [h for before, units in repeats for h in _for_repeat(before, units)]
    for (before, units), (_, later) in pairwise(repeats):
        found += [Hostile(before, units[0], later[0]), Hostile("", before + units[0], later[0])]
    whole = sample(seq) or "a"
    found += [Hostile("", whole), Hostile("", whole + " "), Hostile("", whole[:-1] or "a")]
    return list(dict.fromkeys(found))


def seconds(run: Callable[[str], object], text: str, times: int = 1) -> float:
    """The best of ``times`` runs (the least disturbed one)."""
    best = float("inf")
    for _ in range(times):
        begin = time.perf_counter()
        run(text)
        best = min(best, time.perf_counter() - begin)
    return best


#: Short enough to try every text; the slowest are then ranked again at a length where a quadratic
#: text overtakes a linear one with a larger constant.
_TRIALS = ((1_000, 40), (8_000, None))
SIZE = 16_000  # twice the size of a trimmed ticket; more than every bounded repeat reads
#: Below this a doubling cannot be measured reliably, and it is no danger either: 32,000
#: characters are four times a trimmed ticket.
HARMLESS_SEC = 0.03
MAX_GROWTH = 3.0  # linear is 2, quadratic 4
MEASUREMENTS = 5  # all of them must show the growth; three failed once on a busy machine
#: For 8,000 characters or fewer; today's slowest needs about 0.05 s for them.
TOO_SLOW_SEC = 2.0
SUSPICIOUS_SEC = 5e-5  # per character; today's slowest needs about a tenth of that


def growth_problem(run: Callable[[str], object], texts: Sequence[Hostile]) -> str | None:
    """The slowest texts at single and at double length: a description when the time grows faster
    than linearly in ``MEASUREMENTS`` separate measurements, else ``None``."""
    ranked = _rank(run, _rank(run, texts, 4_000)[:40], SIZE)
    problems = (_grows(run, hostile) for hostile in ranked[:4])
    return next((p for p in problems if p is not None), None)


def slowest(run: Callable[[str], object], texts: Sequence[Hostile], count: int) -> list[Hostile]:
    for size, keep in _TRIALS:
        texts = _rank(run, texts, size)[:keep]
    return list(texts[:count])


def _rank(run: Callable[[str], object], texts: Sequence[Hostile], size: int) -> list[Hostile]:
    """Slowest first. After a text that is far slower than any today the rest is not tried, so a
    bad pattern fails in seconds, not minutes. (``_grows`` decides; this only picks texts.)"""
    timed: list[tuple[float, Hostile]] = []
    for hostile in texts:
        timed.append((seconds(run, hostile.text(size)), hostile))
        if timed[-1][0] > size * SUSPICIOUS_SEC:
            break
    return [hostile for _, hostile in sorted(timed, key=lambda item: -item[0])]


def _grows(run: Callable[[str], object], hostile: Hostile) -> str | None:
    too_slow = _too_slow(run, hostile)
    if too_slow is not None:
        return too_slow
    measured = (_doubling(run, hostile) for _ in range(MEASUREMENTS))
    problems = list(takewhile(lambda problem: problem is not None, measured))
    return problems[-1] if len(problems) == MEASUREMENTS else None


def _too_slow(run: Callable[[str], object], hostile: Hostile) -> str | None:
    """Short texts first: a cubic pattern would take hours at full length."""
    for size in (SIZE // 16, SIZE // 4):
        short = seconds(run, hostile.text(size), 2)
        if short > TOO_SLOW_SEC:
            return f"{hostile}: {short:.3f} s for only {size} characters"
    return None


def _doubling(run: Callable[[str], object], hostile: Hostile) -> str | None:
    double = seconds(run, hostile.text(2 * SIZE), 2)
    single = seconds(run, hostile.text(SIZE), 2)
    if double < max(HARMLESS_SEC, MAX_GROWTH * single):
        return None
    return f"{hostile}: {single:.3f} s for {SIZE}, {double:.3f} s for {2 * SIZE} characters"
