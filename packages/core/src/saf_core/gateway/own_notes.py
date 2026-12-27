"""The agent's own note that a restored database does not know (G-09, safe restore).

Every write looks for its own marker first. That is not enough after a restore: the marker is a hash
that includes the workflow version, so a newer program looks for another one and writes the note a
second time. This search ignores the version. It takes every note of the agent that

- is not older than the message to be answered,
- is of the same kind (the marker looks the same apart from the hash),
- is not known to this database, by its marker or by its id, for any tenant, and
- does not belong to another message, tenant or kind of note, as far as this version can tell. It
  can tell for the versions that are listed where the workflow version is, and for the tenants that
  this database knows.

A note without a marker is unclear: a helpdesk can lose the marker when somebody edits the note, and
another integration can use the same account. An adapter can keep the marker in the text, and it
stays there as ``[ref:…]`` when somebody adds a line. It counts only in a note of our account:
anyone can copy a marker. The kind of note decides first (``OwnNoteSearch.unmarked``). Then a note
with exactly this marker is the one, and a note with an id or with markers that this database knows
is another one. Everything else stays unclear.

It is used only for messages from before the last restore (``reliability.restore``): otherwise a new
workflow may write a new note. When it cannot tell, or the helpdesk does not answer, it raises, and
nothing is written.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry

from ..reliability.ledger import ExecutionLedger, LedgerError
from .echo_filter import is_own_entry

if TYPE_CHECKING:
    from .gateway import NoteRequest, ToolGateway

_MARKER = re.compile(r"saf-([0-9a-f]+)(\..*)?", re.DOTALL)
_IN_TEXT = re.compile(r"\[ref:(saf-[A-Za-z0-9._:-]{1,122})\]")


class OwnNoteNotCheckedError(LedgerError):
    """The ticket could not be read completely, so an earlier note may be hidden."""

    code = "OWN_NOTE_NOT_CHECKED"


class OwnNoteUnclearError(LedgerError):
    """A note of our account has no marker, so nobody can tell whether it is this one."""

    code = "OWN_NOTE_UNCLEAR"


def nobody_can_tell(_text: str) -> bool | None:
    return None


def is_another_note(_text: str) -> bool | None:
    """For warnings: a second one does less harm than none."""
    return False


@dataclass(frozen=True)
class OwnNoteSearch:
    #: The message that the note is about; ``None``: the ticket itself.
    message_id: str | None
    message_at: datetime
    #: From the ticket and the known tenants: the markers of notes about other messages, for other
    #: tenants and of other kinds.
    other_markers: Callable[[CanonicalTicketBundle, Collection[str]], Collection[str]]
    #: Whether a note without a marker is this one, by its text; ``None``: nobody can tell.
    unmarked: Callable[[str], bool | None] = nobody_can_tell


async def forgotten_note(
    gateway: ToolGateway, request: NoteRequest, ledger: ExecutionLedger
) -> str | None:
    """The id of the earlier note; ``None``: there is none, or nothing can have been forgotten."""
    search = request.own_note
    if search is None or not ledger.may_have_forgotten(search.message_at):
        return None
    bundle, bot = await gateway.read_whole_ticket(request.ticket_id)
    others = search.other_markers(bundle, ledger.tenants())

    def unknown(markers: Collection[str]) -> set[str]:
        same = {m for m in markers if _kind(m) == _kind(request.correlation_id)}
        return same - set(others) - ledger.known_markers(same)

    later = _not_older(bundle.entries, search)
    own = [e for e in later if e.kind == "internal_note" and is_own_entry(e, bot)]
    lost = unknown({e.correlation_id for e in own if e.correlation_id})
    for note in own:
        if note.correlation_id in lost:
            return await _note_id(gateway, request.ticket_id, note)
    unmarked = _unmarked_note([e for e in own if e.correlation_id is None], request, ledger)
    if unmarked is not None:
        return unmarked
    if bundle.is_source_incomplete:
        listed = await gateway.note_markers(request.ticket_id)
        shown = {e.correlation_id for e in bundle.entries}
        if listed is None or unknown(listed) - shown:
            raise OwnNoteNotCheckedError("an earlier note may be in the part that was not read")
    return None


def markers_in(text: str) -> set[str]:
    """The markers that the text of a note shows, wherever they stand."""
    return set(_IN_TEXT.findall(text))


def _unmarked_note(
    notes: Sequence[CanonicalTimelineEntry], request: NoteRequest, ledger: ExecutionLedger
) -> str | None:
    answers = {e.entry_id: _is_this_note(e, request, ledger) for e in notes}
    for entry_id, is_this_note in answers.items():
        if is_this_note:
            return entry_id
    if None in answers.values():
        raise OwnNoteUnclearError("a note of this account has no marker")
    return None


def _is_this_note(
    note: CanonicalTimelineEntry, request: NoteRequest, ledger: ExecutionLedger
) -> bool | None:
    assert request.own_note is not None
    by_kind = request.own_note.unmarked(note.body)
    if by_kind is not None:
        return by_kind
    markers = markers_in(note.body)
    if markers == {request.correlation_id}:
        return True
    is_known = bool(ledger.known_results({note.entry_id, note.entry_id.rpartition(":")[2]}))
    others = markers - {request.correlation_id}  # the step of this write is in the ledger already
    is_known = is_known or bool(others) and ledger.known_markers(others) == markers
    return False if is_known else None


def _not_older(
    entries: Sequence[CanonicalTimelineEntry], search: OwnNoteSearch
) -> list[CanonicalTimelineEntry]:
    """After the message in the ticket, or not older by the clock: when in doubt it is not older."""
    ids = [e.entry_id for e in entries]
    start = ids.index(search.message_id) if search.message_id in ids else len(ids)
    return [e for i, e in enumerate(entries) if i > start or e.created_at >= search.message_at]


def _kind(marker: str | None) -> tuple[int, str] | None:
    """The form of the marker without its hash; ``None``: not a marker of this program."""
    found = _MARKER.fullmatch(marker or "")
    return None if found is None else (len(found[1]), found[2] or "")


async def _note_id(gateway: ToolGateway, ticket_id: str, note: CanonicalTimelineEntry) -> str:
    """The id as the adapter gives it for a note; in the ticket it can look different."""
    assert note.correlation_id is not None
    found = await gateway.find_note(ticket_id, note.correlation_id)
    return note.entry_id if found is None else found.note_id
