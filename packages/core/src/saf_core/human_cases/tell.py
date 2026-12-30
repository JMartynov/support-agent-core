"""Tell a person about a case. The message holds ids and the reason, no ticket text. It names no
command to copy: anybody who can write to the ticket could imitate it with another command.

A message without an answer is looked for, never sent again (ADR-005). It is no step of the ledger:
its own unclear outcome would be a new case, with a new message about it. The case stays open and
stays in ``saf-cli health``, whether or not the message arrived.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from saf_adapter_sdk import AdapterError, TicketSystemAdapter

from ..reliability.ledger import REFUSED_BEFORE_SEND
from .store import Case, CaseStore, Notice

log = logging.getLogger(__name__)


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
    """An internal note in the ticket, through the connector."""

    adapter: TicketSystemAdapter

    async def has_arrived(self, case: Case) -> bool:
        found = await self.adapter.find_note_by_correlation_id(str(case.ticket_id), marker(case))
        return found is not None

    async def send(self, case: Case, text: str) -> None:
        await self.adapter.add_internal_note(str(case.ticket_id), text, marker(case))


WAYS: Mapping[str, Callable[[TicketSystemAdapter], Way]] = {"ticket_note": TicketNote}


async def tell(store: CaseStore, way: Way, cases: Sequence[Case]) -> int:
    """How many of them a person was told about now."""
    told = 0
    for case in cases:
        notice = await _notice(store, way, case)
        if notice is not None:
            store.end_notice(case, notice)
        told += notice == "TOLD"
    return told


async def _notice(store: CaseStore, way: Way, case: Case) -> Notice | None:
    """What is known afterwards; ``None``: nothing new."""
    try:
        if await way.has_arrived(case):
            return "TOLD"
    except AdapterError as exc:  # nothing was sent, so this is no attempt
        log.warning("case %s: no look for the message: %s", case.case_id, type(exc).__name__)
        return None
    if case.notice == "SENDING" or not store.begin_notice(case):
        return None
    try:
        await way.send(case, message(case))
    except REFUSED_BEFORE_SEND as exc:
        log.warning("case %s: the message was refused: %s", case.case_id, type(exc).__name__)
        return "NONE"
    except AdapterError as exc:  # it may have arrived: the next run looks for it
        log.warning("case %s: the message is unclear: %s", case.case_id, type(exc).__name__)
        return None
    return "TOLD"
