"""EXECUTE_WITH_LEDGER and RECONCILE for the Mode A runner.

The note write of a run is one ledger step keyed by
``idempotency_key(tenant, ticket, last_msg_hash, WORKFLOW_VERSION, "internal_note")``: the same
ticket message is answered at most once, whatever event replays it. A replay after SUCCEEDED gets
the cached note (0 POSTs), whatever the new decision; after RECONCILING it only reconciles; after
AMBIGUOUS one lookup may settle it, otherwise it is blocked. After FAILED (nothing
was sent) the step is leased again. The payload hash covers the action type, ticket and workflow
version, not the note body or the policy action (owner sign-off pending). Nothing here
knows which helpdesk is behind the adapter.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Collection
from dataclasses import dataclass, replace
from itertools import product

from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry, WriteResult
from saf_adapter_sdk.trimming import is_message

from ..gateway.gateway import NoteRequest
from ..gateway.own_notes import OwnNoteSearch, is_another_note, nobody_can_tell
from ..reliability import (
    AMBIGUOUS_WRITE_OUTCOME,
    ExecutionLedger,
    ExecutionResult,
    HumanQueue,
    HumanReviewRequest,
    IdempotencyPayloadMismatchError,
    KeyParts,
    LedgerError,
    LedgerStatus,
    ReconcileSettings,
    StepKey,
    WriteReconciler,
    idempotency_key,
    payload_hash,
)
from ..reliability.reconciler import SleepFn
from .context import RunContext

log = logging.getLogger(__name__)

WORKFLOW_VERSION = "mode_a.internal_note.v1"
#: Append the old value when ``WORKFLOW_VERSION`` changes: after a restore the notes of these
#: versions are told apart by the message they answer (``gateway.own_notes``).
EARLIER_VERSIONS: tuple[str, ...] = ()
ACTION_TYPE = "internal_note"
#: The warning for a ticket that could not be read; not the answer to its message.
UNREADABLE_ACTION = "internal_note_unreadable"
#: Human-review reason: entries were omitted and none left is a customer/staff entry.
ANSWER_UNVERIFIED = "ANSWER_UNVERIFIED"
L = LedgerStatus


def message_hash(message: CanonicalTimelineEntry) -> str:
    return hashlib.sha256(f"entry\n{message.entry_id}".encode()).hexdigest()


def last_message_hash(bundle: CanonicalTicketBundle) -> str | None:
    """SHA-256 of the newest customer/staff message's id. Internal notes (the bot's or a
    human's) are not messages; the body does not count: ``trim_bundle`` may cut it
    to a bundle-dependent length. A bundle without messages and with nothing
    omitted (e.g. a ticket with an empty description) is keyed on the ticket itself (ticket id
    + created_at, as Mode B). ``None`` only when messages may have been omitted.

    Whether that entry was answered is decided by its ledger step, not by its position: a
    reply that arrived while the bot was working sits before the bot's note and is still
    answered."""
    messages = [e for e in bundle.entries if is_message(e)]
    if messages:
        return message_hash(messages[-1])
    if bundle.older_entries_omitted == 0:  # nothing omitted: the ticket itself is the message
        anchor = f"ticket\n{bundle.ticket_id}\n{bundle.created_at.isoformat()}"
        return hashlib.sha256(anchor.encode()).hexdigest()
    return None


def _to_answer(ctx: RunContext) -> CanonicalTicketBundle:
    bundle = ctx.to_answer or ctx.bundle
    assert bundle is not None
    return bundle


def step_key(ctx: RunContext, action: str = ACTION_TYPE) -> StepKey | None:
    msg = last_message_hash(_to_answer(ctx))
    if msg is None:
        return None
    return _message_key(ctx, msg, action)


def _message_key(ctx: RunContext, msg_hash: str, action: str) -> StepKey:
    tenant = ctx.auth.tenant_id
    key = idempotency_key(KeyParts(tenant, ctx.ticket_id, msg_hash, WORKFLOW_VERSION, action))
    return StepKey(tenant, key, 0)


def own_note_search(ctx: RunContext, action: str) -> OwnNoteSearch:
    """The answer (or the warning) for the newest message, whatever version wrote it."""
    asked = _to_answer(ctx)
    messages = [e for e in asked.entries if is_message(e)]
    mine = (ctx.auth.tenant_id, last_message_hash(asked), action)
    versions = (*EARLIER_VERSIONS, WORKFLOW_VERSION)

    def other_markers(bundle: CanonicalTicketBundle, tenants: Collection[str]) -> set[str]:
        hashes = {message_hash(e) for e in bundle.entries if is_message(e)}
        hashes |= {h for h in (last_message_hash(bundle),) if h is not None}
        notes = product({mine[0], *tenants}, hashes, (ACTION_TYPE, UNREADABLE_ACTION))
        return {
            _marker(idempotency_key(KeyParts(tenant, ctx.ticket_id, h, version, act)))
            for tenant, h, act in notes
            for version in versions
            if (tenant, h, act) != mine
        }

    unmarked = is_another_note if action == UNREADABLE_ACTION else nobody_can_tell
    if not messages:
        return OwnNoteSearch(None, asked.created_at, other_markers, unmarked)
    newest = messages[-1]
    return OwnNoteSearch(newest.entry_id, newest.created_at, other_markers, unmarked)


def note_request(ctx: RunContext, body: str, action: str = ACTION_TYPE) -> NoteRequest:
    bundle, decision = ctx.bundle, ctx.decision
    assert bundle is not None and decision is not None
    key = step_key(ctx, action)
    assert key is not None, "note_request needs a customer/staff entry to answer"
    payload = {
        "action_type": action,
        "ticket_id": ctx.ticket_id,
        "workflow_ver": WORKFLOW_VERSION,
    }
    return NoteRequest(
        key=key,
        payload_hash=payload_hash(payload),
        ticket_id=ctx.ticket_id,
        body=body,
        correlation_id=note_correlation_id(key),
        expected_version=ctx.ticket_version or bundle.version_token,
        own_note=own_note_search(ctx, action),
        still_allowed=ctx.still_on if ctx.has_model_text else None,
    )


def note_correlation_id(key: StepKey) -> str:
    """The note's anchor, derived from the step (tenant, ticket, answered entry, workflow):
    stable for every event about the same message and different for each message.
    An event id would not do: a redelivered event after a new message would find the earlier
    message's note and mark the new one answered without a POST."""
    return _marker(key.idempotency_key)


def _marker(key: str) -> str:
    return f"saf-{key[:24]}"


@dataclass
class _RunQueue:
    """Records the human-review reason on the run, then forwards to the configured queue."""

    ctx: RunContext
    forward: HumanQueue | None

    async def queue_for_human_approval(self, request: HumanReviewRequest) -> None:
        self.ctx.human_review_reason = request.reason
        if self.forward is None:
            # A production host must set AgentRunner.human_queue (human_cases.StoredHumanQueue).
            log.error("no human queue configured: %s for run %s", request.reason, self.ctx.run_id)
            return
        named = replace(request, ticket_id=self.ctx.ticket_id)
        await self.forward.queue_for_human_approval(named)

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        if self.ctx.human_review_reason == request.reason:
            self.ctx.human_review_reason = None
        if self.forward is not None:
            await self.forward.withdraw_human_review(request)


@dataclass
class LedgerWrite:
    """The ledger, reconcile settings and injected time of one run's write."""

    ledger: ExecutionLedger
    settings: ReconcileSettings
    sleep_fn: SleepFn
    human_queue: HumanQueue | None
    occ: bool = False  # the adapter supports optimistic concurrency: check the version first

    def reconciler(self, ctx: RunContext) -> WriteReconciler:
        queue = _RunQueue(ctx, self.human_queue)
        return WriteReconciler(
            self.ledger, self.settings, human_queue=queue, sleep_fn=self.sleep_fn
        )

    async def execute(self, ctx: RunContext, body: str) -> None:
        """EXECUTE_WITH_LEDGER; leaves ``ctx.ledger_result`` RECONCILING when RECONCILE must run.

        With OCC the ticket's current version is compared with the one captured in NORMALIZE
        before the step is leased (PENDING): a change by a human in the meantime raises
        ``StaleContextError`` (STALE_CONTEXT_ABORT, nothing sent, no retry)."""
        if self.occ and ctx.ticket_version is not None:
            await ctx.gateway.assert_version(ctx.ticket_id, ctx.ticket_version)
        try:
            result = await ctx.gateway.write_note_with_ledger(
                note_request(ctx, body), self.ledger, self.settings.window_sec
            )
        except IdempotencyPayloadMismatchError:
            ctx.outcome, ctx.error_code = "FAILED", "IDEMPOTENCY_PAYLOAD_MISMATCH"
            return
        except LedgerError as exc:  # in progress elsewhere, or not confirmed: nothing to reconcile
            ctx.outcome, ctx.error_code = "FAILED", exc.code
            return
        if result.status == L.AMBIGUOUS and result.blocked:  # one lookup, never a POST
            finder = ctx.gateway.note_finder(ctx.ticket_id)
            result = await self.reconciler(ctx).recheck_ambiguous(result.key, finder)
        ctx.ledger_result = result
        if result.status != L.RECONCILING:
            apply_result(ctx, result)

    async def nothing_to_answer(self, ctx: RunContext) -> None:
        """No customer/staff message in the bundle and entries were omitted (``step_key`` is
        None only then): never a write. An unanswered message may be among the
        omitted entries, so a human is asked (``ANSWER_UNVERIFIED``) instead of skipping
        silently. ``ALREADY_ANSWERED`` remains as a defensive fallback."""
        bundle = ctx.bundle
        assert bundle is not None
        ctx.outcome, ctx.error_code = "SKIPPED", "ALREADY_ANSWERED"
        if bundle.older_entries_omitted == 0:
            return
        ctx.error_code = ANSWER_UNVERIFIED
        tenant = ctx.auth.tenant_id
        # One question for each ticket. With the newest entry in the key, the note that tells a
        # person about the question would lead to the next question.
        anchor = hashlib.sha256(b"unverified").hexdigest()
        key = idempotency_key(
            KeyParts(tenant, ctx.ticket_id, anchor, WORKFLOW_VERSION, ACTION_TYPE)
        )
        request = HumanReviewRequest(StepKey(tenant, key, 0), ctx.correlation_id, ANSWER_UNVERIFIED)
        await _RunQueue(ctx, self.human_queue).queue_for_human_approval(request)

    async def reconcile(self, ctx: RunContext) -> None:
        """RECONCILE: Read-after-Timeout with backoff; never a second POST."""
        pending = ctx.ledger_result
        assert pending is not None
        finder = ctx.gateway.note_finder(ctx.ticket_id)
        result = await self.reconciler(ctx).reconcile(pending.key, finder)
        ctx.ledger_result = result
        apply_result(ctx, result)


def apply_result(ctx: RunContext, result: ExecutionResult) -> None:
    """Map the ledger step onto the run outcome."""
    if result.status == L.SUCCEEDED:
        ctx.outcome = "SUCCEEDED"
        ctx.write = WriteResult(
            ok=True,
            note_id=result.external_result_ref,
            ticket_id=ctx.ticket_id,
            correlation_id=result.correlation_id,
            already_existed=result.skipped_duplicate or result.already_existed,
        )
    elif result.status == L.AMBIGUOUS:
        ctx.outcome = "AMBIGUOUS"
        ctx.error_code = result.error_code or "WRITE_OUTCOME_UNKNOWN"
        ctx.human_review_reason = AMBIGUOUS_WRITE_OUTCOME
    else:  # FAILED (branch A) or a blocked PARTIAL_FAILURE step
        ctx.outcome = "FAILED"
        ctx.error_code = result.error_code or f"WRITE_{result.status}"


def audit_decision_type(ctx: RunContext) -> str:
    """The finalisation the audit entry records."""
    if ctx.outcome in ("AMBIGUOUS", "FAILED", "STALE_CONTEXT_ABORT"):
        return ctx.outcome
    return ctx.decision.action if ctx.decision else ctx.outcome


def ledger_audit_fields(ctx: RunContext) -> dict[str, object]:
    result = ctx.ledger_result
    return {
        "idempotency_key": result.key.idempotency_key if result else ctx.asked_key,
        "ledger_status": str(result.status) if result else None,
        "human_review_reason": ctx.human_review_reason,
    }
