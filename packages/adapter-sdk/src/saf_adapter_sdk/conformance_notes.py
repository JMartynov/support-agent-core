"""Conformance checks of the text of an internal note: CONF-19 and CONF-20.

A note quotes ticket text, so everything in it may come from a customer. The core hands over plain
text; the adapter stores it so that staff see exactly that text. In a helpdesk that keeps notes as
HTML the adapter escapes it, once. The core cannot do it: it does not know the format.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Literal

from .conformance_base import Status, require, with_adapter
from .protocol import NoteMarkerSource, TicketSystemAdapter

if TYPE_CHECKING:
    from .conformance import ConformanceTarget

#: Each must be shown, and read back, as it is written here.
SAMPLES = (
    "Host <your-host>:27017 & port",
    'Tag <img src="https://example.test/p.gif" onerror="x()"> end',
    "Link <a href='https://example.test'>Reset</a> end",
    "Script <script>x()</script> end",
    "Typed &lt;b&gt; and &amp;lt; and &#60;i&#62; end",
    "Comment <!-- hidden --> end",
    "Signs 1 < 2 && 3 > 2 end",
)
#: Elements that an adapter may add for line breaks.
_LINE_ELEMENTS = frozenset({"br", "p", "div", "pre"})


@dataclass(frozen=True)
class StoredNote:
    """The note as the helpdesk keeps it, and how the helpdesk shows that value to staff."""

    value: str
    shown_as: Literal["text", "html"]


class _Page(HTMLParser):
    def __init__(self, body: str) -> None:
        super().__init__(convert_charrefs=True)
        self.text = ""
        self.other: list[str] = []
        self.pre = 0  # inside it, line breaks of the source show
        self.feed(body)
        self.close()

    def handle_starttag(self, tag: str, attrs: Sequence[object]) -> None:
        if tag in _LINE_ELEMENTS and not attrs:
            self.text += "\n"
            self.pre += tag == "pre"
        else:
            self.other.append(tag)

    def handle_endtag(self, tag: str) -> None:
        self.pre -= tag == "pre"

    def handle_data(self, data: str) -> None:
        self.text += data if self.pre > 0 else re.sub(r"\s+", " ", data)

    def handle_comment(self, data: str) -> None:
        self.other.append("comment")

    def handle_decl(self, decl: str) -> None:
        self.other.append("declaration")

    def handle_pi(self, data: str) -> None:
        self.other.append("instruction")


def _cid() -> str:
    return f"conf-{uuid.uuid4().hex[:12]}"


def _missing(shown: str) -> list[str]:
    flat = " ".join(shown.split())
    return [sample.split()[0] for sample in SAMPLES if sample not in flat]


async def _identity_holds(a: TicketSystemAdapter, ticket_id: str, copied: str) -> None:
    """``copied`` is a marker that the text of the note quotes."""
    cid, other = _cid(), _cid()
    text = f"{copied.format(other)} is quoted, and at the end {copied.format(other)}"
    first = await a.add_internal_note(ticket_id, text, cid)
    again = await a.add_internal_note(ticket_id, text, cid)
    require(again.already_existed, "a marker quoted in the text hid the note's own marker")
    require(again.note_id == first.note_id, "a quoted marker led to a second note")
    foreign = await a.find_note_by_correlation_id(ticket_id, other)
    require(foreign is None, "a marker quoted in the text counts as a written note")
    entries = (await a.get_ticket_bundle(ticket_id)).entries
    require(all(e.correlation_id != other for e in entries), "an entry has a quoted marker")
    if isinstance(a, NoteMarkerSource):
        markers = await a.list_note_correlation_ids(ticket_id)
        require(cid in markers and other not in markers, "a quoted marker is listed")


async def conf_19(target: ConformanceTarget) -> Status:
    """The text comes back unchanged, and nothing in it changes which note it is."""

    async def run(a: TicketSystemAdapter) -> None:
        for sample in SAMPLES:  # one note each: a bundle is trimmed to a size
            cid = _cid()
            await a.add_internal_note(target.ticket_id, sample, cid)
            entries = (await a.get_ticket_bundle(target.ticket_id)).entries
            body = " ".join(next((e.body for e in entries if e.correlation_id == cid), "").split())
            require(sample in body, f"note text did not come back unchanged: {sample.split()[0]}")

    async def identity(a: TicketSystemAdapter) -> None:
        for copied in ("[ref:{}]", "[REF:{}]"):
            await _identity_holds(a, target.ticket_id, copied)

    await with_adapter(target, run)
    await with_adapter(target, identity)
    return "passed"


async def conf_20(target: ConformanceTarget) -> Status:
    """Staff see the text of a note as it was written: no markup of it takes effect."""
    read = target.stored_note
    if read is None:
        return "skipped"

    async def run(a: TicketSystemAdapter) -> None:
        text = "\n".join(SAMPLES)
        written = await a.add_internal_note(target.ticket_id, text, _cid())
        require(written.note_id is not None, "the write returned no note id")
        stored = await read(a, target.ticket_id, str(written.note_id))
        shown = stored.value
        if stored.shown_as == "html":
            page = _Page(stored.value)
            require(not page.other, f"note text became markup: {sorted(set(page.other))}")
            shown = page.text
        require(not _missing(shown), f"not shown as written: {_missing(shown)}")
        lines = [line.strip() for line in shown.splitlines()]
        require(set(SAMPLES) <= set(lines), "line breaks of the note are lost")

    await with_adapter(target, run)
    return "passed"
