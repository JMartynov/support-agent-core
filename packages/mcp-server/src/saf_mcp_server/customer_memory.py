"""The memory in the chat (H-02): what a note said is kept, and the part ``other_tickets`` shows it
with the customer's other tickets. Off unless ``core.memory.enabled`` is set.

The helpdesk's list decides: only tickets that it has just named as this customer's own, and that
the engineer may see, are looked up. What is shown belongs to the other ticket. So it is no evidence
here, and a reply that copies it is refused (``other_tickets``); rewording is not recognised.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

from saf_adapter_sdk import TicketSummary
from saf_core.memory.earlier import Case, EarlierCase, EarlierCases, Source
from saf_core.models import HandoffCard, TriageProposal

if TYPE_CHECKING:
    from .models import WriteOutcome
    from .service import TicketView
    from .tools_write import WriteRun

log = logging.getLogger(__name__)
SHOWN_FLAG = "earlier_summaries_shown"
ABOUT = (
    " earlier_summaries: what this program stored about that ticket at that time. It may be out of "
    "date and is no proof for a note or a reply: read that ticket first."
)
NOT_READ = " The stored summaries of earlier tickets could not be read."
_NOTED = ("QUEUED", "WRITTEN", "DRY_RUN")


def summary_of(handoff: HandoffCard | None, triage: TriageProposal | None = None) -> str:
    if handoff is not None:
        return handoff.symptom
    return triage.summary if triage is not None else ""


def keep(run: WriteRun, outcome: WriteOutcome, text: str, source: Source) -> None:
    """After a new note. ``text`` has passed the checks of the note. A ticket with hidden
    instructions was forgotten when it was read (``McpBackend.open_for_write``)."""
    b = run.backend
    if b.memory is None or run.view.prompt_injection:
        return
    if outcome.status not in _NOTED or outcome.already_existed or _is_of_another(run, text):
        return
    case = Case(run.ticket_id, run.view.bundle.requester_ref, text, run.audit_seq)
    b.memory.keep(b.auth.tenant_id, case, source)


def _is_of_another(run: WriteRun, text: str) -> bool:
    """A copy from another ticket would be shown here also after that ticket is hidden. ``full``:
    nobody can tell any more."""
    others, ticket_id = run.backend.other_tickets, run.ticket_id
    try:
        own = run.view.client_text
        allowed = f"{run.view.evidence_text}\n{run.backend.evidence.for_ticket(ticket_id)}"
        return others.full or others.is_copied(text, ticket_id, allowed, own)
    except Exception as exc:  # noqa: BLE001 - the note is written: the memory may not fail the call
        log.warning("memory not written: %s", type(exc).__name__)
        return True


def earlier(
    memory: EarlierCases, tenant_id: str, view: TicketView, tickets: Sequence[TicketSummary]
) -> list[EarlierCase] | None:
    """``tickets``: listed now, visible, and not suspicious. ``None``: the memory cannot be read."""
    person = view.bundle.requester_ref
    if person is None or view.prompt_injection:
        return []
    own = [ticket.ticket_id for ticket in tickets if ticket.same_customer]
    return memory.for_tickets(tenant_id, person, own) if own else []
