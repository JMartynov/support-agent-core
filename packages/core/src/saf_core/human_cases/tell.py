"""Tell a person about a case. The message holds ids and the reason, no ticket text. It names no
command to copy: anybody who can write to the ticket could imitate it with another command.

A message without an answer is looked for, never sent again (ADR-005). It is no step of the ledger:
its own unclear outcome would be a new case, with a new message about it. The case stays open and
stays in ``saf-cli health``, whether or not the message arrived.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from saf_adapter_sdk import (
    AdapterError,
    AuthError,
    CanonicalTicketBundle,
    RateLimitError,
    TicketSystemAdapter,
    TransientNetworkError,
)

from ..reliability.ledger import REFUSED_BEFORE_SEND, utc_clock
from ..replies.store import OwnNote, ReplyStore
from .store import Case, CaseStore, Notice

log = logging.getLogger(__name__)
_HELPDESK_FAILS = (TransientNetworkError, RateLimitError, AuthError)


def marker(case: Case) -> str:
    """The ending makes it another kind of note than the answer of a run."""
    named = hashlib.sha256(f"{case.case_id}\n{case.round}".encode()).hexdigest()
    return f"saf-{named[:24]}.case"


def message(case: Case) -> str:
    return "\n".join(
        (
            "A person is needed for this ticket.",
            f"Reason: {case.reason.replace('_', ' ')}",
            f"Case: {case.case_id}",
            "What to do: `saf-cli case list` on the computer of the program (runbook).",
        )
    )


class Way(Protocol):
    """One way to tell a person. Both calls raise ``AdapterError``."""

    async def has_arrived(self, case: Case) -> bool: ...

    async def send(self, case: Case, text: str) -> None: ...


@dataclass(frozen=True)
class TicketNote:
    """An internal note in the ticket, through the connector. The note changes the version of the
    ticket, so ``replies`` learns about it: otherwise a prepared reply could not be sent."""

    adapter: TicketSystemAdapter
    tenant_id: str
    replies: ReplyStore | None = None

    async def has_arrived(self, case: Case) -> bool:
        found = await self.adapter.find_note_by_correlation_id(str(case.ticket_id), marker(case))
        return found is not None

    async def send(self, case: Case, text: str) -> None:
        ticket = str(case.ticket_id)
        before = None if self.replies is None else await self._read(ticket)
        version = before.version_token if before else None
        done = await self.adapter.add_internal_note(ticket, text, marker(case), version)
        if self.replies and before and version and done.note_id and done.new_version:
            moved = (version, done.new_version)
            note = OwnNote(done.note_id, *moved, utc_clock(), before.requester_ref)
            try:
                self.replies.record_own_note(self.tenant_id, ticket, note)
            except sqlite3.Error as exc:  # the note is there; only a prepared reply is refused
                log.warning("the note of a case was not recorded: %s", type(exc).__name__)

    async def _read(self, ticket_id: str) -> CanonicalTicketBundle | None:
        try:
            return await self.adapter.get_ticket_bundle(ticket_id)
        except Exception as exc:  # noqa: BLE001 - often the case is that it cannot be read
            log.warning("a case's ticket could not be read: %s", type(exc).__name__)
            return None


WAYS: Mapping[str, Callable[[TicketSystemAdapter, str, ReplyStore | None], Way]] = {
    "ticket_note": TicketNote
}


async def tell(store: CaseStore, way: Way, cases: Sequence[Case], most: int) -> int:
    """How many of them a person was told about now. A ticket gets one message, however many of its
    cases are open: the message itself changes the ticket, which may start a run and a new case."""
    busy = {case.ticket_id for case in store.open_cases() if case.notice != "NONE"}
    told = 0
    for case in _some(cases, "SENDING", most):
        told += await _look_again(store, way, case)
    # One case for each ticket, and only then the limit: a ticket with many must not use it up.
    first = {case.ticket_id: case for case in cases if case.ticket_id not in busy}
    for case in _some(list(first.values()), "NONE", most):
        told += await _first(store, way, case)
    return told


def _some(cases: Sequence[Case], notice: Notice, most: int) -> list[Case]:
    """The newest first: old ones that never succeed must not keep the others waiting."""
    return [case for case in reversed(cases) if case.notice == notice][:most]


async def _look_again(store: CaseStore, way: Way, case: Case) -> bool:
    """It was sent once without an answer. It is never sent again."""
    try:
        arrived = await way.has_arrived(case)
    except AdapterError as exc:
        log.warning("case %s: no look for the message: %s", case.case_id, type(exc).__name__)
        return False
    if arrived:
        store.end_notice(case, "TOLD")
    return arrived


async def _first(store: CaseStore, way: Way, case: Case) -> bool:
    try:
        if await way.has_arrived(case):
            store.end_notice(case, "TOLD")
            return True
    except AdapterError as exc:
        log.warning("case %s: no look for the message: %s", case.case_id, type(exc).__name__)
        # Is it this ticket and not the helpdesk, it counts as an attempt, so that it ends.
        if not isinstance(exc, _HELPDESK_FAILS) and store.begin_notice(case):
            store.end_notice(case, "NONE")
        return False
    return store.begin_notice(case) and await _send(store, way, case)


async def _send(store: CaseStore, way: Way, case: Case) -> bool:
    try:
        await way.send(case, message(case))
    except REFUSED_BEFORE_SEND as exc:
        log.warning("case %s: the message was refused: %s", case.case_id, type(exc).__name__)
        store.end_notice(case, "NONE")
        return False
    except AdapterError as exc:  # it may have arrived: the next run looks for it
        log.warning("case %s: the message is unclear: %s", case.case_id, type(exc).__name__)
        return False
    store.end_notice(case, "TOLD")
    return True
