"""What was already found out for the same person (H-02): one short summary for each earlier ticket.

Off unless ``core.memory.enabled`` is set. A summary is written after a hand-over in the chat or a
finished automatic run, and the chat shows it on another ticket of the same person.

- **Who may see it** is asked from the helpdesk at that moment, not remembered: the caller first
  gets the person's tickets that may be seen, and asks here only for those.
- **Suspicious text is not kept.** What was kept of such a ticket before is deleted.
- It is earlier information about another ticket, never evidence for a note or a reply.
- **Erasure:** a row belongs to the person's reference, so ``gdpr delete-subject`` removes it. A
  person whose reference the list of erasures could not hold is not remembered at all, and nothing
  is written if anybody of the tenant was erased while the text was made.
- Nothing here raises for a missing, locked or damaged memory: the ticket goes on without it. The
  log gets the kind of the error, never a reference or a text.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Literal

from saf_storage_sqlite import Database

from ..guardrails.pii_strip import strip_pii
from .clock import Clock, parse_iso, utc_now
from .erasure_list import is_opaque
from .errors import MemoryLayerError
from .manager import MemoryConfig, MemoryManager
from .summaries import CaseSummary, NewSummary
from .trust import (
    StoredInjectionBlockedError,
    TaintedText,
    TrustLevel,
    detect_stored_injection,
    guard_memory_write,
)

if TYPE_CHECKING:
    from ..config import MemorySettings

log = logging.getLogger(__name__)
#: [proposed] About 300 tokens for all of them together.
MAX_SHOWN = 3
MAX_CHARS = 400
CUT = " [cut]"
#: A space further from the end than this is no good place to cut: too much would be lost.
_NEAR_END = 40
#: What a person was told goes before the summary of an automatic run.
Source = Literal["handover", "run"]
_SOURCES: tuple[Source, ...] = ("handover", "run")


@dataclass(frozen=True)
class Case:
    """What is to be kept of a ticket."""

    ticket_id: str
    subject_ref: str | None = field(repr=False)
    text: str = field(repr=False)
    #: ``EarlierCases.audit_seq`` from before the ticket was read. ``None``: not known, so nothing
    #: is written.
    audit_seq: int | None


@dataclass(frozen=True)
class EarlierCase:
    ticket_id: str
    #: When the text was written; the ticket may have changed since.
    as_of: datetime
    text: str = field(repr=False)


@contextmanager
def _never_in_the_way(what: str) -> Iterator[None]:
    try:
        yield
    except (sqlite3.Error, MemoryLayerError, ValueError, KeyError, OSError) as exc:
        log.warning("memory not %s: %s", what, type(exc).__name__)


class EarlierCases:
    def __init__(self, manager: MemoryManager) -> None:
        self._memory = manager

    @classmethod
    def of(
        cls, db: Database, settings: MemorySettings, clock: Clock = utc_now
    ) -> EarlierCases | None:
        """``None``: the memory is switched off."""
        if not settings.enabled:
            return None
        config = MemoryConfig(summary_ttl=timedelta(days=settings.keep_days))
        return cls(MemoryManager(db, clock=clock, config=config))

    # ------------------------------------------------------------------ write
    def keep(self, tenant_id: str, case: Case, source: Source) -> None:
        """Replaces what the same source said about the ticket before."""
        if case.audit_seq is None or not case.text.strip():
            return
        if not case.subject_ref or not is_opaque(case.subject_ref):
            return
        with _never_in_the_way("written"):
            try:
                self._write(tenant_id, case, case.subject_ref, source)
            except StoredInjectionBlockedError:
                self._delete(tenant_id, case.ticket_id)
                log.warning("memory not written: the text looks like an instruction")
        with _never_in_the_way("cleaned up"):
            self._memory.summaries.delete_expired(tenant_id)

    def _write(self, tenant_id: str, case: Case, subject_ref: str, source: Source) -> None:
        # As written: joined lines would hide a command at the start of a line.
        guard_memory_write(case.text, field="case_summaries.summary")
        text = _cut(strip_pii(" ".join(case.text.split())).text)
        if not text:
            return
        tainted = TaintedText(text, TrustLevel.UNTRUSTED_EXTERNAL)
        new = NewSummary(subject_ref, _id(source, case.ticket_id), tainted, case.ticket_id)
        others = self._memory.summaries.people_of(tenant_id, case.ticket_id) - {subject_ref}
        if others:  # the ticket belongs to another person now
            self._delete(tenant_id, case.ticket_id)
        self._memory.summaries.write(tenant_id, new, audit_seq=case.audit_seq)

    def forget(self, tenant_id: str, ticket_id: str) -> None:
        """For a ticket that turned out to be suspicious, or that is gone."""
        with _never_in_the_way("deleted"):
            # First a look, without waiting: deleting would wait for another process that writes.
            if self._memory.summaries.people_of(tenant_id, ticket_id):
                self._delete(tenant_id, ticket_id)

    def _delete(self, tenant_id: str, ticket_id: str) -> None:
        for source in _SOURCES:
            self._memory.summaries.delete(tenant_id, _id(source, ticket_id))

    # ------------------------------------------------------------------ read
    def audit_seq(self) -> int | None:
        """Ask before the ticket is read: ``keep`` then sees an erasure since. ``None``: the memory
        cannot be read."""
        with _never_in_the_way("read"):
            return self._memory.summaries.audit_seq()
        return None

    def for_tickets(
        self, tenant_id: str, subject_ref: str, visible: Collection[str]
    ) -> list[EarlierCase] | None:
        """The newest of these tickets first. ``visible``: ids that the helpdesk has just named as
        this person's tickets and that may be seen. ``None``: the memory cannot be read."""
        with _never_in_the_way("read"):
            found = self._memory.summaries.for_tickets(tenant_id, subject_ref, visible)
            chosen: dict[str, CaseSummary] = {}
            for source in _SOURCES:
                for one in found:
                    if one.session_id and one.summary_id == _id(source, one.session_id):
                        chosen.setdefault(one.session_id, one)
            fine = [_case(one) for one in chosen.values() if not _is_suspicious(one)]
            return sorted(fine, key=lambda case: case.as_of, reverse=True)[:MAX_SHOWN]
        return None


def _cut(text: str) -> str:
    """At a space: half a number is another number."""
    if len(text) <= MAX_CHARS:
        return text
    start = text[: MAX_CHARS - len(CUT) + 1]
    whole, _, last = start.rpartition(" ")
    if not whole or len(last) > _NEAR_END:
        # Some languages write no spaces: there only a number or a Latin word is left out.
        end = len(start) - 1
        while end and _is_latin_or_digit(start[end - 1]):
            end -= 1
        whole = start[:end].rstrip()
    return whole + CUT if whole else ""


def _is_latin_or_digit(char: str) -> bool:
    return "!" <= char <= "~" or char.isdigit()


def _id(source: Source, ticket_id: str) -> str:
    return f"{source}:{ticket_id}"


def _is_suspicious(summary: CaseSummary) -> bool:
    """Again at each read: the patterns may know more than on the day it was written."""
    return detect_stored_injection(summary.summary.text)


def _case(summary: CaseSummary) -> EarlierCase:
    text = _cut(summary.summary.text)
    return EarlierCase(str(summary.session_id), parse_iso(summary.created_at), text)
