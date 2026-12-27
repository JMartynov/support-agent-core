"""Searches an attachment on this computer and returns a short extract (H-13).

The result always says how much was read (``Coverage``): a file that was read in part must never
look clean.
"""

from __future__ import annotations

import codecs
import contextlib
import re
import time
from collections import Counter, deque
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field, replace

from .archives import Member, Readable, broken_is_refused, members, open_content
from .hiding import HIDDEN_KEY, KEY_EDGE, KEY_MARK, Hiding, visible
from .kinds import HEAD_BYTES, AttachmentRefused, encoding_of, require_text
from .limits import DEFAULT_LIMITS, Limits
from .passwords import passwords_in
from .problems import KnownProblem
from .store import Stored

CONTEXT_LINES = 3
HEAD_LINES = 5
SHOWN_CHARS = 400  # of one line, around the search text
MAX_LINES = 60  # of one answer
MAX_GROUPS = 25  # different error lines
_GROUPS_KEPT = 1000
_CHUNK = 64 * 1024
#: Plain words: a regular expression with the same words takes 50 times as long per line.
ERROR_WORDS = (
    *"ERROR FATAL SEVERE CRITICAL PANIC Exception OutOfMemory outOfMemory".split(),  # noqa: SIM905
    *("failed", "Failed", "denied", "Caused by", "level=error", "level=fatal", "[error]"),
    *('"level":"error"', '"level":"fatal"', '"s":"E"', '"s":"F"'),  # also with a space
)
_DIGITS = re.compile(r"\d+")
_KEY_EDGE_CHARS = 60  # the longest text of ``KEY_EDGE``


@dataclass(frozen=True)
class Query:
    """Without ``find`` and ``from_line``: known problems and error lines."""

    member: int | None = None  # a file in a ZIP; None: all of them
    find: str | None = None  # plain text, upper and lower case are the same
    from_line: int = 1


@dataclass(frozen=True)
class Finding:
    line: int
    text: str
    member: int | None = None
    count: int = 1  # how many similar lines


@dataclass(frozen=True)
class ProblemFound:
    problem: KnownProblem
    places: tuple[tuple[int | None, int], ...]  # member and line of each text


@dataclass
class Coverage:
    lines: int = 0
    members_read: int = 0
    members_total: int = 0  # 0: not an archive with a list of files
    stopped_by: str | None = None  # "size_limit" or "time_limit"
    cut_lines: int = 0  # longer than the limit
    hidden_lines: int = 0  # private keys
    undecodable: int = 0  # characters

    @property
    def everything(self) -> bool:
        gaps = self.cut_lines + self.hidden_lines + self.undecodable
        return gaps == 0 and self.stopped_by is None and self.members_read == self.members_total


@dataclass(frozen=True)
class Report:
    coverage: Coverage
    lines: tuple[Finding, ...]
    problems: tuple[ProblemFound, ...] = ()
    matches: int = 0  # lines with the search text (at least, with ``more``), or different errors
    more: bool = False  # not everything found is in ``lines``
    #: Passwords recognised in the lines shown (``passwords``); empty when they were hidden.
    passwords: tuple[str, ...] = ()


# ------------------------------------------------------------------ lines of a file


class _Stop(Exception):
    pass


@dataclass
class _Reader:
    """Decodes a stream into lines and keeps the limits of the whole call."""

    limits: Limits
    coverage: Coverage
    monotonic: Callable[[], float]
    hide_passwords: bool = False
    left: int = 0
    until: float = 0

    def __post_init__(self) -> None:
        self.left = self.limits.unpacked_bytes
        self.until = self.monotonic() + self.limits.read_sec

    def _chunks(self, file: Readable) -> Iterator[bytes]:
        """At most the bytes that are left for this call, whatever the headers say."""
        while chunk := file.read(min(_CHUNK, self.left + 1)):
            if len(chunk) > self.left:
                self._stop("size_limit")
            if self.monotonic() > self.until:
                self._stop("time_limit")
            self.left -= len(chunk)
            yield chunk

    def _stop(self, reason: str) -> None:
        self.coverage.stopped_by = reason
        raise _Stop

    def lines(self, file: Readable) -> Iterator[str]:
        """Everything after this sees the lines as they are shown, also the search."""
        hiding = Hiding() if self.hide_passwords else str
        for raw in self._raw_lines(file):
            self.coverage.undecodable += raw.count("\ufffd")
            line = hiding(visible(raw))
            self.coverage.lines += 1
            self.coverage.hidden_lines += line == HIDDEN_KEY
            yield line

    def _raw_lines(self, file: Readable) -> Iterator[str]:
        chunks = self._chunks(file)
        first = next(chunks, b"")
        require_text(first[:HEAD_BYTES])
        decoder = codecs.getincrementaldecoder(encoding_of(first))("replace")
        splitter = _Splitter(self.limits.line_chars, KEY_MARK if self.hide_passwords else "")
        try:
            for chunk in _with_first(first, chunks):
                yield from splitter.take(decoder.decode(chunk))
            yield from splitter.take(decoder.decode(b"", final=True))
            yield from splitter.end()
        finally:
            self.coverage.cut_lines += splitter.cut_lines


@dataclass
class _Splitter:
    """Text pieces to lines. The rest of a line that is too long is dropped, not collected; it is
    only searched for the beginning of a private key, whose next lines have to be hidden."""

    max_chars: int
    key_mark: str  # stands for a key that begins in the dropped part
    cut_lines: int = 0
    _pending: str = ""
    _cut: str | None = None  # the kept part of a line whose end has not arrived yet
    _dropped: str = ""  # the last characters that were dropped
    _in_key: bool = False

    def take(self, text: str) -> Iterator[str]:
        *whole, self._pending = (self._pending + text).split("\n")
        for line in whole:
            yield self._finished(line)
        if self._cut is not None or len(self._pending) > self.max_chars:
            self._drop(self._pending)
            self._pending = ""

    def end(self) -> Iterator[str]:
        if self._pending or self._cut is not None:
            yield self._finished(self._pending)

    def _finished(self, line: str) -> str:
        if self._cut is None and len(line) <= self.max_chars:
            return line
        self._drop(line)
        kept = f"{self._cut} {self.key_mark if self._in_key else ''}".rstrip()
        self._cut, self._dropped, self._in_key = None, "", False
        return kept

    def _drop(self, text: str) -> None:
        if self._cut is None:
            self.cut_lines += 1
            # Without the last word: it may be the first half of a password.
            self._cut = text[: self.max_chars].rpartition(" ")[0]
        text = self._dropped + text
        for edge in KEY_EDGE.finditer(text):
            self._in_key = edge.group(1).upper() == "BEGIN"
        self._dropped = text[-_KEY_EDGE_CHARS:]


def _with_first(first: bytes, rest: Iterator[bytes]) -> Iterator[bytes]:
    yield first
    yield from rest


# ------------------------------------------------------------------ what to look for


@dataclass
class _Overview:
    """The first lines, different error lines and the configured known problems."""

    known: Sequence[KnownProblem]
    head: list[Finding] = field(default_factory=list)
    groups: dict[str, Finding] = field(default_factory=dict)
    counts: Counter[str] = field(default_factory=Counter)
    seen: dict[str, tuple[int | None, int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._wanted = {t: t.casefold() for p in self.known for t in p.all_of}

    def take(self, member: int | None, number: int, line: str) -> None:
        if number <= HEAD_LINES:
            self.head.append(Finding(number, line, member))
        self._look_for_problems(member, number, line)
        plain = line.replace('": "', '":"')
        if any(word in plain for word in ERROR_WORDS):
            self._group(Finding(number, line, member))

    def _look_for_problems(self, member: int | None, number: int, line: str) -> None:
        if not self._wanted:
            return
        folded = line.casefold()
        for text in [t for t, wanted in self._wanted.items() if wanted in folded]:
            self.seen[text] = (member, number)
            del self._wanted[text]  # the first place is enough

    def _group(self, finding: Finding) -> None:
        """Similar lines differ only in numbers (times, ids) and count as one."""
        key = _DIGITS.sub("0", finding.text[:300])
        if key in self.groups or len(self.groups) < _GROUPS_KEPT:
            self.groups.setdefault(key, finding)
            self.counts[key] += 1

    def report(self, coverage: Coverage) -> Report:
        groups = [Finding(f.line, f.text, f.member, self.counts[k]) for k, f in self.groups.items()]
        head = [f for f in self.head if f.member == self.head[0].member] if self.head else []
        shown = {(f.member, f.line) for f in groups[:MAX_GROUPS]}
        lines = [*(f for f in head if (f.member, f.line) not in shown), *groups[:MAX_GROUPS]]
        found = [
            ProblemFound(p, tuple(self.seen[t] for t in p.all_of))
            for p in self.known
            if all(t in self.seen for t in p.all_of)
        ]
        more = len(groups) > MAX_GROUPS
        return Report(coverage, tuple(lines), tuple(found), len(groups), more)


@dataclass
class _Search:
    """The lines around a text, or a piece of the file from a line on."""

    query: Query
    lines: list[Finding] = field(default_factory=list)
    before: deque[Finding] = field(default_factory=lambda: deque(maxlen=CONTEXT_LINES))
    after: int = 0
    matches: int = 0
    more: bool = False

    def __post_init__(self) -> None:
        self._text = (self.query.find or "").casefold()

    def take(self, member: int | None, number: int, line: str) -> None:
        if number == 1:  # another file: its lines are not the context of the last one
            self.before.clear()
            self.after = 0
        if self.more or number < self.query.from_line:
            return
        finding = Finding(number, line, member)
        if self._text in line.casefold():
            self.matches += 1
            self._show([*self.before, finding])
            self.after = CONTEXT_LINES
        elif self.after:
            self.after -= 1
            self._show([finding])
        else:
            self.before.append(finding)

    def _show(self, found: list[Finding]) -> None:
        self.before.clear()
        room = MAX_LINES - len(self.lines)
        self.more = self.more or len(found) > room
        self.lines += found[:room]

    def report(self, coverage: Coverage) -> Report:
        matches = self.matches if self.query.find else 0
        return Report(coverage, tuple(self.lines), (), matches, self.more)


# ------------------------------------------------------------------ the report


def _selected(stored: Stored, query: Query, limits: Limits) -> list[Member]:
    found = members(stored.path, stored.kind, limits)
    if query.member is None:
        return found
    chosen = [m for m in found if m.number == query.member]
    if not chosen:
        raise AttachmentRefused("no_such_member")
    if chosen[0].reason is not None:
        raise AttachmentRefused(chosen[0].reason)
    return chosen


def _read_one(stored: Stored, member: int | None, reader: _Reader, to: _Overview | _Search) -> None:
    with open_content(stored.path, stored.kind, member or 1, reader.limits) as file:
        for number, line in enumerate(reader.lines(file), start=1):
            to.take(member, number, line)


def _read(stored: Stored, chosen: list[Member], reader: _Reader, to: _Overview | _Search) -> None:
    if stored.kind != "zip":
        _read_one(stored, None, reader, to)
        return
    coverage = reader.coverage
    coverage.members_total = len(chosen)
    for member in [m for m in chosen if m.reason is None]:
        try:
            with broken_is_refused():
                _read_one(stored, member.number, reader, to)
        except AttachmentRefused:
            if len(chosen) == 1:
                raise
            continue  # not text after all; it stays missing in ``members_read``
        coverage.members_read += 1


def _shortened(text: str, find: str | None) -> str:
    """The part around the search text."""
    if len(text) <= SHOWN_CHARS:
        return text
    at = text.casefold().find(find.casefold()) if find else 0
    start = max(0, min(at - SHOWN_CHARS // 4, len(text) - SHOWN_CHARS))
    end = start + SHOWN_CHARS
    return f"{'[cut] ' if start else ''}{text[start:end]}{' [cut]' if end < len(text) else ''}"


@dataclass(frozen=True)
class Tools:
    """What a search needs besides the file and the question."""

    known: Sequence[KnownProblem] = ()
    limits: Limits = DEFAULT_LIMITS
    monotonic: Callable[[], float] = time.monotonic
    hide_passwords: bool = False


def read_report(stored: Stored, query: Query, tools: Tools) -> Report:
    """Blocking and bounded by ``tools.limits``: call it in a thread."""
    coverage = Coverage()
    reader = _Reader(tools.limits, coverage, tools.monotonic, tools.hide_passwords)
    plain = query.find is None and query.from_line == 1
    to: _Overview | _Search = _Overview(tools.known) if plain else _Search(query)
    with broken_is_refused(), contextlib.suppress(_Stop):
        _read(stored, _selected(stored, query, tools.limits), reader, to)
    report = to.report(coverage)
    passwords = () if tools.hide_passwords else passwords_in([f.text for f in report.lines])
    lines = tuple(replace(f, text=_shortened(f.text, query.find)) for f in report.lines)
    return replace(report, lines=lines, passwords=passwords)
