"""Echo suppression in INGEST (T-13 FR-13-02, ADR-008).

The agent's own note changes the ticket (``updated_at`` / version), so the next ``pull_changes``
returns the ticket again. That change is an echo and must not start a new run (0 LLM calls,
0 notes). A ticket is an echo only when all of these hold:

1. the newest timeline entry is the agent's own (``is_agent_action`` or written by
   ``bot_actor_ref``);
2. the newest customer/staff message is already answered: a note carrying the correlation id of
   that message's ledger step is in the bundle, or that step is SUCCEEDED in the ledger;
3. no audit event by someone else (status, assignment, …) is newer than the agent's entry.

An approved reply that this installation sent counts as the agent's own entry (issue #86,
``reliability.sent_replies``), so the message it answers stays the newest one.

A new customer or staff message after the note breaks (1) and (2): it is processed normally.
When in doubt the ticket is processed; the execution ledger still prevents a second note.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from saf_adapter_sdk import CanonicalAuditEvent, CanonicalTicketBundle, CanonicalTimelineEntry


@dataclass(frozen=True)
class EchoCheck:
    """``answer_correlation_id``: the note anchor of the newest message's ledger step;
    ``answered_in_ledger``: that step is SUCCEEDED."""

    bot_actor_ref: str | None
    answer_correlation_id: str | None
    answered_in_ledger: bool = False


def _is_bot(actor_ref: str | None, flagged: bool, bot_actor_ref: str | None) -> bool:
    return flagged or (bot_actor_ref is not None and actor_ref == bot_actor_ref)


def is_own_entry(entry: CanonicalTimelineEntry, bot_actor_ref: str | None) -> bool:
    return _is_bot(entry.author_ref, entry.is_agent_action, bot_actor_ref)


def _answered(bundle: CanonicalTicketBundle, check: EchoCheck) -> bool:
    if check.answered_in_ledger:
        return True
    anchor, bot = check.answer_correlation_id, check.bot_actor_ref
    if anchor is None:
        return False
    return any(e.correlation_id == anchor and is_own_entry(e, bot) for e in bundle.entries)


def _changed_by_others_after(
    events: Sequence[CanonicalAuditEvent], entry: CanonicalTimelineEntry, bot: str | None
) -> bool:
    return any(
        # ``>=``: a change in the same second as the note is not known to be older (fail-safe)
        ev.occurred_at >= entry.created_at and not _is_bot(ev.actor_ref, ev.is_agent_action, bot)
        for ev in events
    )


def is_echo(
    bundle: CanonicalTicketBundle, events: Sequence[CanonicalAuditEvent], check: EchoCheck
) -> bool:
    if not bundle.entries:
        return False
    last = bundle.entries[-1]
    bot = check.bot_actor_ref
    if not is_own_entry(last, bot) or not _answered(bundle, check):
        return False
    return not _changed_by_others_after(events, last, bot)
