"""Preparing a reply and showing its status (H-07). Nothing in this module can approve or send."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from saf_adapter_sdk import ReplyContext, reply_match_hash

from ..identity import RUN_DETAILS, articles
from ..models import DraftReplyProposal
from ..reliability.audit_trail import AuditTrailWriter
from .checks import OwnWriting, TextFindings
from .config import RepliesConfig
from .gate import TOPIC_UNKNOWN, ReplyGate
from .models import UNSETTLED, Draft, ReplyRefused, ReplyState, Target, exact_hash
from .store import Outcome, OwnNote, ReplyStore

DECISION_TYPE = "customer_reply"


@dataclass(frozen=True)
class ReplyProposal:
    """The outcome of ``prepare``: a stored draft, or why there is none."""

    draft: Draft | None = None
    #: The ticket must go to a person (stop topic, flag ...); a corrected text does not help.
    stop_reasons: list[str] = field(default_factory=list)
    #: The text must be changed.
    problems: list[str] = field(default_factory=list)
    #: Named to the writer only, never in the audit trail.
    lost_characters: list[str] = field(default_factory=list)


class ReplyRecords:
    """The store and the audit trail of one tenant."""

    def __init__(
        self,
        store: ReplyStore,
        audit: AuditTrailWriter,
        tenant_id: str,
        now: Callable[[], datetime],
    ) -> None:
        self.store = store
        self.audit = audit
        self.tenant_id = tenant_id
        self.now = now
        self.purge()

    def purge(self) -> None:
        self.store.purge(self.now())

    def own_notes(self, ticket_id: str) -> tuple[str, ...]:
        return self.store.own_notes(self.tenant_id, ticket_id)

    def sent_messages(self, ticket_id: str) -> tuple[str, ...]:
        """The helpdesk's ids of the replies that this installation sent on the ticket."""
        drafts = self.store.drafts(self.tenant_id, ticket_id)
        return tuple(draft.message_ref for draft in drafts if draft.message_ref)

    def own_writing(self, ticket_id: str) -> OwnWriting:
        """The recorded notes and the replies whose text is still stored."""
        drafts = self.drafts(ticket_id)
        texts = tuple(draft.text for draft in drafts if draft.text)
        sent = frozenset(draft.match_hash for draft in drafts if draft.message_ref)
        return OwnWriting(frozenset(self.own_notes(ticket_id)), texts, sent)

    def target(self, context: ReplyContext) -> Target:
        return Target.of(context, self.store.hashed)

    def draft(self, reply_id: str) -> Draft:
        self.purge()
        found = self.store.draft(self.tenant_id, reply_id)
        if found is None:
            raise ReplyRefused("unknown_reply")
        return found

    def drafts(self, ticket_id: str | None = None) -> list[Draft]:
        self.purge()
        return self.store.drafts(self.tenant_id, ticket_id)

    def refused(self, context: ReplyContext, reasons: Sequence[str]) -> None:
        """Counted for the approval screen; labels only, never the text."""
        record = {
            "ticket_id": context.ticket_id,
            "action": "reply_refused",
            "reasons": list(reasons),
        }
        self.audit.append(self.tenant_id, DECISION_TYPE, record)
        self.store.record_refusal(
            self.tenant_id, context.ticket_id, context.requester_ref, self.now()
        )

    def record(self, draft: Draft, action: str, **extra: object) -> None:
        """IDs, labels and hashes only (ADR-010): never the text, an address or a name."""
        record = {
            "ticket_id": draft.ticket_id,
            "correlation_id": draft.reply_id,
            "action": action,
            "status": str(draft.state),
            "text_hash": draft.text_hash,
            "kb_ids": list(draft.kb_ids),
            **{name: value for name, value in extra.items() if value is not None},
        }
        self.audit.append(self.tenant_id, DECISION_TYPE, record)


NOT_KEPT = "helpdesk_cannot_keep_characters"


class ReplyDesk:
    def __init__(self, gate: ReplyGate, records: ReplyRecords, config: RepliesConfig) -> None:
        self.gate = gate
        self.records = records
        self.config = config

    async def prepare(
        self, ticket_id: str, proposal: DraftReplyProposal, known_stops: Sequence[str] = ()
    ) -> ReplyProposal:
        """Check the text against the current conversation and store it. Nothing is sent.
        ``known_stops``: reasons the caller already found for handing the ticket to a person."""
        context = await self.gate.context(ticket_id, self.records.own_notes(ticket_id))
        reasons = await self.gate.stop_reasons(context, proposal.text)
        stops = list(dict.fromkeys([*known_stops, *reasons]))
        if stops:
            self.records.refused(context, stops)
            return ReplyProposal(stop_reasons=stops)
        lost = await self.gate.lost_characters(proposal.text)
        found = await self.gate.findings(proposal, context, self.records.own_writing(ticket_id))
        problems = [*([NOT_KEPT] if lost else []), *found.problems]
        if problems:
            self.records.refused(context, problems)
            return ReplyProposal(problems=problems, lost_characters=lost)
        return ReplyProposal(draft=self._stored(context, proposal, found))

    async def stops(self, ticket_id: str) -> list[str]:
        """Why every reply on this ticket would be refused, before one is written. Not recorded."""
        context = await self.gate.context(ticket_id, self.records.own_notes(ticket_id))
        return await self.gate.stop_reasons(context, "")

    async def problems_for_a_person(
        self, ticket_id: str, proposal: DraftReplyProposal, known_stops: Sequence[str] = ()
    ) -> list[str] | None:
        """What is wrong with a text that only a person may send, because nobody has rated the
        topic of the ticket. ``None``: something else stops it, or a person would have to confirm a
        passage or a character, and a note cannot ask that. Nothing is recorded."""
        context = await self.gate.context(ticket_id, self.records.own_notes(ticket_id))
        reasons = await self.gate.stop_reasons(context, proposal.text)
        if known_stops or reasons != [TOPIC_UNKNOWN]:
            return None
        found = await self.gate.findings(proposal, context, self.records.own_writing(ticket_id))
        if found.problems:
            return list(found.problems)
        open_question = found.doubts or await self.gate.lost_characters(proposal.text)
        return None if open_question else []

    def _stored(
        self, context: ReplyContext, proposal: DraftReplyProposal, found: TextFindings
    ) -> Draft:
        """The same text for the same conversation is stored once."""
        doubts = tuple(sorted({doubt.label for doubt in found.doubts}))
        text_hash = exact_hash(proposal.text)
        for old in self.records.drafts(context.ticket_id):
            known = (old.text_hash, old.target.context_token, old.doubts)
            same = known == (text_hash, context.context_token, doubts)
            if same and old.state == ReplyState.PREPARED:
                return old
        now = self.records.now()
        draft = Draft(
            reply_id=f"reply_{uuid.uuid4().hex}",
            tenant_id=self.records.tenant_id,
            ticket_id=context.ticket_id,
            text=proposal.text,
            text_hash=text_hash,
            match_hash=reply_match_hash(proposal.text),
            target=self.records.target(context),
            channel=context.channel,
            kb_ids=tuple(proposal.cited_kb_ids),
            template_ids=tuple(proposal.cited_template_ids),
            state=ReplyState.PREPARED,
            created_at=now,
            expires_at=now + timedelta(seconds=self.config.draft_ttl_sec),
            updated_at=now,
            subject_hash=self.records.store.hashed(context.requester_ref)
            if context.requester_ref
            else None,
            doubts=doubts,
        )
        marked = [f"doubtful:{label}" for label in doubts]
        # no audit record, no draft
        by = self.gate.rules.auth.staff_ref
        cited = {RUN_DETAILS: {"articles": articles(found.cited)}} if found.cited else {}
        self.records.record(draft, "reply_prepared", reasons=marked or None, staff_ref=by, **cited)
        self.records.store.add(draft)
        return draft

    async def is_waiting(self, ticket_id: str) -> bool:
        """Whether a person can still approve a prepared reply for this conversation. Reading the
        drafts marks the expired ones first. Our own notes are no change (issue #183)."""
        try:
            context = await self.gate.context(ticket_id, self.records.own_notes(ticket_id))
        except ReplyRefused:
            return False
        return any(
            draft.state == ReplyState.PREPARED
            and draft.target.context_token == context.context_token
            for draft in self.records.drafts(ticket_id)
        )

    def may_have_been_sent(self, ticket_id: str) -> bool:
        """Whether the outcome of a reply on this ticket is still open (issue #183)."""
        return any(draft.state in UNSETTLED for draft in self.records.drafts(ticket_id))

    def end_waiting(self, ticket_id: str, reply_ids: Collection[str], reason: str) -> int:
        """Cancel these replies if they still wait for approval; how many."""
        waiting = [d for d in self.records.drafts(ticket_id) if d.state == ReplyState.PREPARED]
        ended = 0
        for draft in waiting:
            if draft.reply_id not in reply_ids:
                continue
            outcome = Outcome(ReplyState.CANCELLED, reason)
            now = self.records.now()
            done = self.records.store.settle(draft, outcome, {ReplyState.PREPARED}, now)
            if done.state == ReplyState.CANCELLED:
                self.records.record(done, "reply_cancelled", reasons=[reason])
                ended += 1
        return ended

    def status(self, ticket_id: str) -> list[Draft]:
        return self.records.drafts(ticket_id)

    def record_own_note(
        self,
        ticket_id: str,
        note_ref: str | None,
        versions: tuple[str | None, str | None],
        requester_ref: str | None = None,
    ) -> None:
        """The agent's own note moved the ticket between ``versions`` (ADR-013 sec. 3)."""
        # Without all three nothing is known for sure: the next version check fails closed.
        before, after = versions
        if not note_ref:
            return
        if not (before and after):
            return
        note = OwnNote(note_ref, before, after, self.records.now(), requester_ref)
        self.records.store.record_own_note(self.records.tenant_id, ticket_id, note)

    async def edit(self, reply_id: str, text: str) -> ReplyProposal:
        """Prepare a changed text in place of a prepared reply; the old one is cancelled. The new
        text passes the same checks and needs its own approval."""
        old = self.records.draft(reply_id)
        if old.state != ReplyState.PREPARED:
            raise ReplyRefused("reply_not_prepared", f"state:{old.state}")
        proposal = DraftReplyProposal(
            text=text, cited_kb_ids=list(old.kb_ids), cited_template_ids=list(old.template_ids)
        )
        result = await self.prepare(old.ticket_id, proposal)
        if result.draft is not None and result.draft.reply_id != old.reply_id:
            outcome = Outcome(ReplyState.CANCELLED, "replaced_by_edit")
            self.records.store.settle(old, outcome, {ReplyState.PREPARED}, self.records.now())
            self.records.record(old, "reply_replaced", reasons=[f"by:{result.draft.reply_id}"])
        return result
