"""What the approver sees (H-07). Pure functions: a review in, lines out.

Every line of foreign text is wrapped here and starts with a prefix this module writes, so no text
can imitate the frame, hide below it or run into the next line. Nothing of this is ever logged.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator, Mapping, Sequence

from saf_adapter_sdk import ReplyContext

from ..guardrails.normalize import normalize
from .approvers import PersonApprover
from .doubts import DOUBTFUL, Finding
from .sender import Review

WIDTH = 64  # columns of text after the prefix
#: The widest framed row. In a narrower window the terminal breaks rows, and a piece of the text
#: could then look like a line of this module.
MIN_COLUMNS = 80
_AROUND = 3  # rows shown before and after a doubtful passage
PAGE_LINES = 20
_CUSTOMER_LINES = 40
_FIELD_LINES = 8


Doubts = Mapping[int, Sequence[Finding]]


def printable(text: str) -> str:
    """No terminal control sequences: what is shown is what is there."""
    return "".join(c if c.isprintable() or c == "\n" else "\N{REPLACEMENT CHARACTER}" for c in text)


def _columns(char: str) -> int:
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def _most_columns(char: str) -> int:
    """East Asian terminals show some signs ("ambiguous") in two columns."""
    return 2 if unicodedata.east_asian_width(char) == "A" else _columns(char)


def _wrapped(line: str) -> list[str]:
    parts, width = [""], 0
    for char in line:
        if width + _most_columns(char) > WIDTH:
            parts.append("")
            width = 0
        parts[-1] += char
        width += _most_columns(char)
    return parts


def _rows(text: str) -> Iterator[tuple[int, str, str]]:
    """Where each shown row starts in the text, its label and its content."""
    start = 0
    for number, line in enumerate(printable(text).split("\n"), start=1):
        for index, part in enumerate(_wrapped(line)):
            yield start, "+" if index else str(number), part
            start += len(part)
        start += 1  # the line break


def framed(text: str, name: str) -> list[str]:
    """``name  12 | text``; the wrapped rest of a line has ``+`` instead of a number."""
    return [f"{name} {label:>4} | {part}" for _, label, part in _rows(text)]


def _mark(row: tuple[int, str], doubt: Finding) -> str:
    """``^`` under the characters of the row that belong to the passage, or nothing."""
    start, part = row
    inside = [doubt.start <= start + i < doubt.end for i in range(len(part))]
    signs = (("^" if hit else " ") * _columns(c) for c, hit in zip(part, inside, strict=True))
    return "".join(signs).rstrip()


def _block(row: tuple[int, str, str], name: str, doubts: Doubts) -> list[str]:
    """One framed row and the ``MARK`` lines below it. A row of the text starts with ``name``, so
    the text cannot write a ``MARK`` line itself (in a window of ``MIN_COLUMNS`` or more)."""
    start, label, part = row
    out = [f"{name} {label:>4} | {part}"]
    for number, places in doubts.items():
        marks = [mark for mark in (_mark((start, part), place) for place in places) if mark]
        out += [f"{'MARK':<{len(name)}} {number:>4} | {mark}" for mark in marks]
    return out


def _marked(review: Review) -> list[str]:
    doubts = {n: asked.places for n, asked in enumerate(review.questions, start=1)}
    return [line for row in _rows(review.text) for line in _block(row, "REPLY", doubts)]


def _around(rows: list[tuple[int, str, str]], places: Sequence[Finding]) -> list[int]:
    """The numbers of the rows that hold one of the places or stand next to such a row."""
    marked = [
        index
        for index, (start, _, part) in enumerate(rows)
        if any(_mark((start, part), place) for place in places)
    ]
    near = {i for index in marked for i in range(index - _AROUND, index + _AROUND + 1)}
    return sorted(near & set(range(len(rows))))


def doubt_lines(review: Review, number: int) -> list[str]:
    """What question ``number`` (from 1) is about: every place of the words with the rows around
    it, as what matters may stand next to the words the rule found."""
    places = review.questions[number - 1].places
    rows = list(_rows(review.text))
    out = [
        "",
        f"Mark {number} of {len(review.questions)}: {DOUBTFUL[places[0].label]}",
        f"Places in the reply: {len(places)}. The rows around each one:",
    ]
    previous = -1
    for index in _around(rows, places):
        if index != previous + 1:
            out.append("(...)")  # rows of the reply are left out here
        out += _block(rows[index], "PASSAGE", {number: places})
        previous = index
    return out if previous == len(rows) - 1 else [*out, "(...)"]


def _check_lines(review: Review) -> list[str]:
    ticket, day = review.for_ticket, review.last_day
    return [
        f"Doubtful passages to confirm: {len(review.questions)}",
        f"Other drafts for this ticket: {ticket.refused} refused, {ticket.marked} marked.",
        f"All tickets, last 24 hours: {day.refused} refused, {day.marked} marked.",
        "The checks are a hint only. No mark does not mean that a text is good.",
    ]


def _target_lines(context: ReplyContext) -> list[str]:
    show = context.display
    label = "TEST (test system and test recipient)" if context.is_test_target else "LIVE CUSTOMER"
    rows = [
        ("Target", label),
        ("System", show.system or "not reported by the adapter"),
        ("Channel", context.channel),
        ("From", show.sender or "not reported by the adapter"),
        ("To", show.recipient or context.recipient_ref),
    ]
    if context.channel == "email":
        rows.append(("Subject", show.subject or "(none)"))
    return [line for name, value in rows for line in field_lines(name, value)]


def field_lines(name: str, value: str, most: int | None = None) -> list[str]:
    """One value from the helpdesk, on lines of its own that carry its name. ``most``: the
    characters that are shown."""
    lines = framed(value[:most].replace("\n", " "), name)
    cut = len(lines) > _FIELD_LINES or (most is not None and len(value) > most)
    more = [f"{name} (cut, {len(value)} characters)"] if cut else []
    return [*lines[:_FIELD_LINES], *more]


def _ticket_lines(ticket_id: str, context: ReplyContext) -> list[str]:
    """The number that the helpdesk shows, and the id if it is another one."""
    number = (context.number or "").strip() or ticket_id
    other = [] if number == ticket_id else field_lines("Ticket id", ticket_id)
    return [*field_lines("Ticket", number), *other, *field_lines("Topic", context.subject)]


def _newest_message(context: ReplyContext) -> list[str]:
    client = [e for e in context.entries if e.kind == "client"]
    if not client:
        return []
    lines = framed(normalize(client[-1].body), "CUSTOMER")
    hidden = len(lines) - _CUSTOMER_LINES
    more = [f"({hidden} more lines: read them in the helpdesk)"] if hidden > 0 else []
    return ["Newest customer message:", *lines[:_CUSTOMER_LINES], *more, ""]


def review_lines(review: Review) -> list[str]:
    draft, context = review.draft, review.context
    count = f"{len(review.text.split(chr(10)))} lines, {len(review.text)} characters"
    return [
        f"Reply {draft.reply_id}",
        *_ticket_lines(draft.ticket_id, context),
        "",
        *_newest_message(context),
        f"The reply, {count}. Only lines that start with REPLY are sent:",
        *_marked(review),
        f"End of the reply ({count}).",
        *_check_lines(review),
        "",
        *_target_lines(context),
    ]


def approver_line(approver: PersonApprover) -> str:
    since = approver.registered_at or "unknown date"
    line = f"Approver {approver.approver_id}, key {approver.fingerprint}, registered {since}"
    if not approver.renewed_from:
        return line
    return (
        f"{line}\nThe key was {approver.renewed_from}. It was renewed now, with a stronger check."
    )


def pages(lines: list[str]) -> list[list[str]]:
    return [lines[i : i + PAGE_LINES] for i in range(0, len(lines), PAGE_LINES)]
