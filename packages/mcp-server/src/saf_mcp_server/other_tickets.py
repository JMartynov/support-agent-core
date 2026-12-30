"""Text of one customer's ticket must not reach another customer.

In one chat the model can see many tickets, so it could copy from the wrong one. Every tool result
passes ``remembering`` before it leaves the server; what it shows of a ticket is remembered, and
copied text is found in a prepared reply and in a free note. The memory knows nothing after a
restart, and it cannot see a retelling in other words: the person who approves the reply remains the
last check.
"""

from __future__ import annotations

import functools
import html
import logging
import re
from collections.abc import Awaitable, Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel
from saf_adapter_sdk import TicketFinder
from saf_core.guardrails.decoding import rule_text
from saf_core.replies.text_shape import fold

if TYPE_CHECKING:
    from .service import McpBackend

log = logging.getLogger(__name__)
UNTRUSTED_TEXT_TAG = "untrusted_attachment_text"
LABEL = "text_from_another_ticket"
#: The memory is full: what was shown later is not known, so no reply can be checked.
LABEL_INTERNAL = "text_from_an_internal_source"
#: No ticket id can look like this.
_INTERNAL = "(internal source)"
LABEL_FULL = "other_tickets_not_checked"
#: Runs and values of all tickets together (about 50 MB).
MAX_ENTRIES = 500_000
#: So many words in a row are a copy, not a common phrase.
RUN = 6
#: Staff messages share greetings, closings and usual steps with every reply.
STAFF_RUN = 12
#: See ``_joined``.
MIN_PIECE = 2
#: A whole subject counts from this many words on, a part of it from ``RUN`` words on. A shorter one
#: ("Login fails") is a common phrase and is not recognised; the person who approves sees it.
MIN_SUBJECT = 4
MIN_VALUE = 4
#: Fields that this server writes itself. Any other text in a result is text of the ticket, so a
#: new field is remembered unless somebody adds it here.
OWN_FIELDS = frozenset(
    {
        "article",  # what the model wrote: it can belong to another ticket than the open one
        "certainty",
        "correlation_id",
        "found_at",
        "guide",
        "hint",
        "internal",  # ``remember_internal``
        "meaning",
        "next_cursor",
        "next_step",
        "not_available",
        "note",
        "reason",
        "since_token",
        "stage_task",
        "summary",
        # Names from the helpdesk's own lists, the same for every ticket (``names.py``).
        "category_name",
        "group_name",
        "priority_name",
        "status_name",
        "values",
        "version_token",
    }
)
#: Text from inside a file. A reply to the same ticket may repeat it. Nothing else that
#: was shown is allowed by itself: a result can repeat what the model wrote.
FILE_FIELDS = frozenset({"extract", "name"})
_DATE = re.compile(r"\d{4}-\d\d-\d\d(?!\d)")
_WORD = re.compile(r"\w+")
#: Scripts without spaces between the words, and how many characters in a row are more than a usual
#: phrase [proposed]. Thai, Lao, Burmese and Khmer spell words out, so they need more of them.
_UNSPACED = (
    (re.compile("[\u3041-\u30ff\u3400-\u9fff\U00020000-\U0003ffff]"), 24),
    (re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff]"), 40),
)
#: Between two words. The dots inside "2026.11.0" are none.
_BREAK = re.compile(r"[.,;:!?()]\s|\s\(|\n")
#: After ``fold``: "Kündigung", "Kuendigung" and "Kundigung" are one spelling. Also "blue" loses its
#: "e", but on both sides of the comparison.
_UMLAUT = re.compile(r"(?<=[aou])e+")
#: Ids, order numbers, versions, host names, paths: a digit or an inner dot makes it a value.
_VALUE = re.compile(r"\w(?:[\w.:/\\@+-]*\w)?")
_TELLING = re.compile(r"\d|\w\.\w")
_SEPARATOR = re.compile(r"([:/\\@]+)")
MAX_PORT = 65_535
#: What the server puts around each line of a file extract: ``line:`` or ``member:line:``.
_LINE_NUMBER = re.compile(r"^(?:\d+:)?\d+: ", re.M)
_SIMILAR = re.compile(r" \(\+\d+ similar\)$", re.M)
_BOUNDARY = re.compile(r"</?untrusted_[a-z_]+>")
_CUT_MARK = re.compile(r" \[cut(?:: (?:at least )?\d+ characters omitted)?\]")
Tool = Callable[..., Awaitable[Any]]


def _plain(text: str) -> str:
    return fold(text).casefold()


def _one_spelling(plain: str) -> str:
    return _UMLAUT.sub("", plain)


def _pieces(value: str) -> Iterator[str]:
    """The value and its parts: a host name counts with and without scheme, port and path. A port
    after a host name is no value of its own, but a number in a path is."""
    yield value
    split = ["", "", *_SEPARATOR.split(value)]  # part, separator, part, separator, ...
    for before, sign, part in zip(split[::2], split[1::2], split[2::2], strict=False):
        if not (sign == ":" and _is_port(before, part)):
            yield part.strip(".+-")


def _is_port(host: str, part: str) -> bool:
    known_host = "." in host or host == "localhost"
    return known_host and part.isdecimal() and len(part) <= 5 and int(part) <= MAX_PORT


def _values(plain: str) -> frozenset[str]:
    # As written too: in one spelling a short value could fall below ``MIN_VALUE``.
    written = {*_VALUE.findall(plain), *_VALUE.findall(_one_spelling(plain))}
    found = (piece for value in written for piece in _pieces(value))
    return frozenset(v for v in found if len(v) >= MIN_VALUE and _TELLING.search(v))


def _around_dates(texts: Iterable[str]) -> list[str]:
    """No run of words goes across a date: "no answer at least since 2026-12-26" is no copy."""
    return [part for text in texts for part in _DATE.split(text)]


def _runs(texts: Iterable[str], *sizes: int, unit: re.Pattern[str] = _WORD) -> frozenset[int]:
    """Runs of words within one text. Hashes, because the words would need much more memory."""
    return frozenset(
        hash(tuple(words[i : i + size]))
        for words in map(unit.findall, map(_one_spelling, texts))
        for size in sizes
        for i in range(len(words) - size + 1)
    )


def _joined(texts: Iterable[str], own: str) -> frozenset[int]:
    """Runs that are two pieces of the ticket itself, set apart by a sign or a line break: "Example
    App. Version 2.1 on Windows 11" is no copy because another ticket has that in one sentence.
    Without a sign the check stays strict. A copied sentence still passes if it has a sign exactly
    between two pieces that this customer wrote as well; the person who approves sees it.
    Subjects and internal sources keep the strict check."""
    own_runs = _runs(_around_dates([own]), *range(MIN_PIECE, STAFF_RUN))
    found: set[int] = set()
    for text in map(_one_spelling, _around_dates(texts)):
        matches = list(_WORD.finditer(text))
        words = [m.group() for m in matches]
        for join in range(MIN_PIECE, len(words) - MIN_PIECE + 1):
            if not _BREAK.search(text[matches[join - 1].end() : matches[join].start()]):
                continue
            around = words[join - MIN_PIECE : join], words[join : join + MIN_PIECE]
            if all(_is_own(piece, own_runs) for piece in around):
                found |= _runs_across(words, join, own_runs)
    return frozenset(found)


def _runs_across(words: list[str], join: int, own_runs: Collection[int]) -> set[int]:
    return {
        hash(tuple(words[start : start + size]))
        for size in (RUN, STAFF_RUN)
        for start in range(max(0, join - size + 1), min(join, len(words) - size + 1))
        if _is_own(words[start:join], own_runs) and _is_own(words[join : start + size], own_runs)
    }


def _is_own(piece: list[str], own_runs: Collection[int]) -> bool:
    """One word is the edge of a longer piece, which the caller has checked."""
    return len(piece) == 1 or hash(tuple(piece)) in own_runs


def shares_words(text: str, source: str, size: int) -> bool:
    """Whether ``text`` repeats ``size`` words in a row of ``source``, or in a script without spaces
    as many characters as ``_UNSPACED`` says."""
    ours, theirs = _with_decoded(text), _with_decoded(source)
    return bool(_runs(ours, size) & _runs(theirs, size)) or any(
        _runs(ours, most, unit=script) & _runs(theirs, most, unit=script)
        for script, most in _UNSPACED
    )


@dataclass(frozen=True)
class _Shown:
    subjects: frozenset[tuple[str, ...]] = frozenset()
    runs: frozenset[int] = frozenset()
    values: frozenset[str] = frozenset()

    def __or__(self, other: _Shown) -> _Shown:
        return _Shown(
            self.subjects | other.subjects, self.runs | other.runs, self.values | other.values
        )

    def __len__(self) -> int:
        return len(self.subjects) + len(self.runs) + len(self.values)


def _bare(text: str) -> str:
    """Without what the server put around the text."""
    return html.unescape(_CUT_MARK.sub("", _BOUNDARY.sub("", text)))


def _unnumbered(name: str, bare: str) -> str:
    """A file extract without its line numbers: they are no values, and text goes across lines."""
    if name != "extract":
        return bare
    return _SIMILAR.sub("", _LINE_NUMBER.sub("", bare))


def _without_extracts(evidence: str) -> str:
    """File extracts in the evidence have line numbers; ``_files`` has the same text."""
    first, *others = evidence.split(f"<{UNTRUSTED_TEXT_TAG}>")
    return "\n".join([first, *(o.partition(f"</{UNTRUSTED_TEXT_TAG}>")[2] for o in others)])


def _with_decoded(bare: str) -> tuple[str, ...]:
    try:
        return _plain(bare), _plain(rule_text(bare))
    except Exception as exc:  # noqa: BLE001 - one bad text must not hide a whole result
        log.error("shown text could not be decoded: %s", type(exc).__name__)
        return (_plain(bare),)


def _shown(name: str, text: str, by_staff: bool) -> _Shown:
    bare = _bare(text)
    words = tuple(_WORD.findall(_one_spelling(_plain(bare))))
    texts = _with_decoded(_unnumbered(name, bare))
    whole = name == "subject" and len(words) >= MIN_SUBJECT
    return _Shown(
        frozenset({words} if whole else ()),
        # With the line numbers too: a copy can keep them.
        _runs(_around_dates({*texts, _plain(bare)}), STAFF_RUN if by_staff else RUN),
        _values("\n".join(texts)),
    )


@dataclass(frozen=True)
class _Place:
    """Which ticket a part of a result is about, and whether staff wrote it."""

    ticket_id: str | None
    by_staff: bool = False

    def inside(self, fields: Mapping[str, object]) -> _Place:
        named = fields.get("ticket_id")
        ticket_id = named if isinstance(named, str) else self.ticket_id
        return _Place(ticket_id, fields.get("kind") == "staff")


def _parts(value: object, place: _Place, name: str) -> list[tuple[object, _Place, str]]:
    if isinstance(value, Mapping):
        here = place.inside(value)
        return [(item, here, key) for key, item in value.items() if key not in OWN_FIELDS]
    if isinstance(value, list | tuple):
        return [(item, place, name) for item in value]
    return []


def _texts(value: object, place: _Place, name: str = "") -> Iterator[tuple[_Place, str, str]]:
    if isinstance(value, str):
        yield place, name, value
    for part in _parts(value, place, name):
        yield from _texts(*part)


@dataclass
class OtherTickets:
    _tickets: dict[str, _Shown] = field(default_factory=dict)
    _files: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    _entries: int = 0
    full: bool = False

    def remember(self, result: object, ticket_id: str | None = None) -> None:
        """Every text of a tool result, for the ticket that is named next to it or around it."""
        fields = result.model_dump() if isinstance(result, BaseModel) else result
        for place, name, text in _texts(fields, _Place(ticket_id)):
            if place.ticket_id is None:
                continue
            is_new = self._add(place.ticket_id, _shown(name, text, place.by_staff))
            if is_new and name in FILE_FIELDS:
                self._files.setdefault(place.ticket_id, []).append((name, _bare(text)))

    def remember_internal(self, text: str) -> None:
        self._add(_INTERNAL, _shown("internal", text, by_staff=False))

    def _add(self, ticket_id: str, new: _Shown) -> bool:
        """A later, shorter view does not make it forget, and a full memory is never silent. Tells
        whether something new was remembered."""
        old = self._tickets.get(ticket_id, _Shown())
        both = old | new
        if self._entries + len(both) - len(old) > MAX_ENTRIES:
            self.full = True
            return False
        self._entries += len(both) - len(old)
        self._tickets[ticket_id] = both
        return len(both) > len(old)

    def problem(self, reply: str, ticket_id: str, allowed: str, own: str = "") -> str | None:
        """Why ``reply`` for ``ticket_id`` is refused, as a label. ``allowed`` is what may be
        repeated: the ticket itself and the knowledge. What the ticket's files showed is added.
        ``own``: only the customer's messages of this ticket (``_joined``)."""
        if self._copied(reply, ticket_id, allowed, own):
            return LABEL
        if self._copied(reply, ticket_id, allowed, internal=True):
            return LABEL_INTERNAL
        return LABEL_FULL if self.full else None

    def is_copied(self, note: str, ticket_id: str, allowed: str, own: str = "") -> bool:
        """For an internal note: does it repeat another ticket? Internal sources may be there."""
        return self._copied(note, ticket_id, allowed, own)

    def extracts(self, ticket_id: str) -> str:
        """What the files of the ticket showed, without line numbers."""
        files = self._files.get(ticket_id, [])
        return "\n".join(_unnumbered(name, bare) for name, bare in files if name == "extract")

    def _known(self, ticket_id: str, allowed: str) -> tuple[str, str]:
        """What the ticket itself says, without and with the line numbers of its files. The numbers
        may be copied with a text, but they allow no value: the model chooses them."""
        files = self._files.get(ticket_id, [])
        unnumbered = [_without_extracts(allowed), *(_unnumbered(*file) for file in files)]
        return _plain("\n".join(unnumbered)), _plain("\n".join(bare for _, bare in files))

    def _others(self, ticket_id: str, internal: bool) -> list[_Shown]:
        if internal:
            return [self._tickets[_INTERNAL]] if _INTERNAL in self._tickets else []
        own = (ticket_id, _INTERNAL)
        return [shown for other, shown in self._tickets.items() if other not in own]

    def _copied(
        self, reply: str, ticket_id: str, allowed: str, own: str = "", *, internal: bool = False
    ) -> bool:
        # As written, because nothing in it may be skipped, and decoded.
        texts = _plain(reply), _plain(rule_text(reply))
        known = self._known(ticket_id, allowed)
        runs = _runs(_around_dates(texts), RUN, STAFF_RUN)
        runs -= _runs(_around_dates(known), RUN, STAFF_RUN)
        if own:
            runs -= _joined(texts, _plain(own))
        values = _values("\n".join(texts)) - _values(known[0]) - _own_dates(known[0])
        others = self._others(ticket_id, internal)
        if any(runs & shown.runs or values & shown.values for shown in others):
            return True
        subjects = {subject for shown in others for subject in shown.subjects}
        return _repeats_a_subject(texts, known, subjects)


def _own_dates(known: str) -> frozenset[str]:
    """The days in the ticket's own times, and today: another ticket can name the same day."""
    return frozenset({*_DATE.findall(known), datetime.now(UTC).date().isoformat()})


def _repeats_a_subject(
    texts: Iterable[str], known: Iterable[str], subjects: Collection[tuple[str, ...]]
) -> bool:
    sizes = {len(subject) for subject in subjects}
    in_reply = _runs(texts, *sizes) - _runs(known, *sizes)
    return any(hash(subject) in in_reply for subject in subjects)


def _shows_other_tickets(backend: McpBackend) -> bool:
    """A finder names other tickets too (part ``other_tickets``), also without the search. An
    article is read on many tickets later, so then every ticket that was read counts."""
    if isinstance(backend.adapter, TicketFinder):
        return True
    functions = (backend.ticket_search, backend.sources, backend.article_drafts)
    return any(function is not None for function in functions)


def remembering(backend: McpBackend, tool: Tool) -> Tool:
    """Around every tool: nothing of a ticket leaves the server without being remembered."""

    @functools.wraps(tool)
    async def call(**arguments: Any) -> Any:
        result = await tool(**arguments)
        # From the first read on: the ticket that is open when others are listed counts as well.
        if _shows_other_tickets(backend):
            backend.other_tickets.remember(result, arguments.get("ticket_id"))
        return result

    return call
