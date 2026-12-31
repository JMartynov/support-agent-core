"""Approving and sending one prepared reply (ADR-013). Used by the approver's command and by
test runs; the MCP server never imports this module.

``send`` order: approval (signature, approver, unused, in its time, exact text) → switches →
fresh conversation (version chain, fingerprint, thread, recipient) → ticket and text checks →
confirmed doubts → the approval is used up → audit record → execution ledger → one post. An
unknown outcome is only looked up, never sent again (ADR-005).
"""

from __future__ import annotations

import hmac
import logging
import math
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial

from saf_adapter_sdk import (
    AdapterError,
    NotFoundError,
    ReplyContext,
    ReplyLookup,
    ReplyNotPossibleError,
    ReplyRef,
    ReplyRequest,
    StaleContextError,
    is_same_version,
)

from ..gateway.egress import EgressCircuitOpenError, EgressGuard, EgressGuards
from ..gone import TICKET_UNAVAILABLE, read_or_gone
from ..models import DraftReplyProposal
from ..reliability.ledger import (
    REFUSED_BEFORE_SEND,
    ExecutionLedger,
    LedgerEntry,
    LedgerStatus,
    LedgerStep,
    StepChange,
    StepKey,
    payload_hash,
)
from ..reliability.reconciler import HumanReviewRequest, ReconcileSettings, WriteReconciler
from ..reliability.sent_replies import ACTION_TYPE, reply_step_key
from .approvers import Approver, ApproverFile, ScriptedApprover
from .checks import TextFindings
from .config import RepliesConfig
from .desk import ReplyRecords
from .doubts import RULES_VERSION, Finding, questions
from .gate import ReplyGate
from .models import (
    UNSETTLED,
    Approval,
    Draft,
    ReplyRefused,
    ReplyState,
    Target,
    exact_hash,
)
from .rights import to_send
from .store import Counts, Outcome

log = logging.getLogger(__name__)
S = ReplyState
L = LedgerStatus
#: A message that is proven to be out corrects any of these.
_NOT_SUCCEEDED = frozenset(L) - {L.SUCCEEDED}


@dataclass(frozen=True)
class Confirmation:
    """The approver answered one question about one display of a reply."""

    review_id: str
    #: Every place of the same doubtful words.
    places: tuple[Finding, ...]


@dataclass(frozen=True)
class Review:
    """What the approver is shown; an approval is bound to exactly this."""

    draft: Draft
    context: ReplyContext = field(repr=False)
    shown_at: datetime
    doubts: tuple[Finding, ...] = ()
    #: See ``TextFindings``: what the test script may confirm on a test account.
    only_supported_skips: bool = False
    #: Other drafts: for the ticket, and for all tickets in the last 24 hours.
    for_ticket: Counts = Counts(0, 0)
    last_day: Counts = Counts(0, 0)
    review_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def questions(self) -> tuple[Confirmation, ...]:
        """What must be confirmed, one by one, before this reply can be approved."""
        found = questions(self.text, self.doubts)
        return tuple(Confirmation(self.review_id, places) for places in found)

    @property
    def text(self) -> str:
        assert self.draft.text is not None
        return self.draft.text


class _NoQueue:
    """The draft's own state (AMBIGUOUS) is what a person sees; there is no second queue."""

    async def queue_for_human_approval(self, request: HumanReviewRequest) -> None:
        log.warning("customer reply outcome needs a person: %s", request.reason)

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        return None


class ReplySender:
    def __init__(
        self,
        gate: ReplyGate,
        records: ReplyRecords,
        ledger: ExecutionLedger,
        config: RepliesConfig,
        recheck: Callable[[], None] = lambda: None,
    ) -> None:
        """``recheck`` raises if the settings on the disk are no longer the ones in use."""
        self.gate = gate
        self.records = records
        self.ledger = ledger
        self.config = config
        self._same_settings = recheck
        self._approvers = ApproverFile(config.approver_file)
        self._egress: EgressGuards | None = None

    # ------------------------------------------------------------------ approve
    async def review(self, reply_id: str) -> Review:
        """Load what the approver must read; refused (and cancelled) if anything changed."""
        draft = self._prepared(reply_id)
        shown_at = self.records.now()
        context = await self._context(draft)
        found = await self._recheck(draft, draft.target, context)
        counts = self.records.store.other_drafts(draft, shown_at - timedelta(days=1))
        return Review(draft, context, shown_at, found.doubts, found.only_supported_skips, *counts)

    async def _context(self, draft: Draft) -> ReplyContext:
        """The conversation now. The reply is cancelled if the ticket is gone, not if
        only something else, such as its thread, was not found."""
        own = self.records.own_notes(draft.ticket_id)
        try:
            return await read_or_gone(lambda: self.gate.context(draft.ticket_id, own))
        except NotFoundError:
            if await self._is_gone(draft.ticket_id):
                self.cancel(draft.reply_id, TICKET_UNAVAILABLE)
            raise

    async def _is_gone(self, ticket_id: str) -> bool:
        try:
            await self.gate.adapter.get_ticket_bundle(ticket_id)
        except NotFoundError:
            return True
        except AdapterError:  # not known, so nothing ends
            return False
        return False

    def _allowed(self, approver: Approver, context: ReplyContext) -> bool:
        """``test_targets_only`` binds persons as well."""
        test_only = self.config.reaches_only_test_targets
        return approver.allows(context) and (context.is_test_target or not test_only)

    def _require_right(self, approver: Approver, doubts: Sequence[Finding]) -> None:
        """Of a person: from the approver file, whatever the object says. The test script has no
        entry there; ``allows`` and ``may_confirm`` are its limits."""
        if type(approver) is not ScriptedApprover:
            self._approvers.require(approver, to_send(_labels(doubts)))

    def approve(
        self, review: Review, approver: Approver, confirmed: Sequence[Confirmation] = ()
    ) -> Approval:
        """Record the approval of the reviewed text and conversation. Sends nothing.
        ``confirmed``: exactly the ``questions`` of this review, answered by a person, or
        by the test script where that is configured (``ScriptedApprover.may_confirm``)."""
        unattended = self.config.scripted_approver.confirm_data_validation_on_test_account
        if unattended and not approver.scripted:  # never an installation where persons approve
            raise ReplyRefused("unattended_test_only")
        draft = self._prepared(review.draft.reply_id)
        if draft.text_hash != exact_hash(review.text):
            raise ReplyRefused("text_changed")
        self._require_right(approver, review.doubts)
        if not self._allowed(approver, review.context):
            raise ReplyRefused("not_a_test_target")
        _require_answers(review, approver, confirmed)
        now = self.records.now()
        read_for = (now - review.shown_at).total_seconds()
        if not 0 <= read_for <= self.config.review_ttl_sec:
            raise ReplyRefused("review_expired")
        approval = Approval(
            approval_id=f"approval_{uuid.uuid4().hex}",
            tenant_id=draft.tenant_id,
            ticket_id=draft.ticket_id,
            reply_id=draft.reply_id,
            text_hash=draft.text_hash,
            target=self.records.target(review.context),
            approver_id=approver.approver_id,
            scripted=approver.scripted,
            issued_at=now,
            expires_at=now + timedelta(seconds=self.config.approval_ttl_sec),
            confirmed=review.doubts,
            rules_version=RULES_VERSION,
        )
        approval = replace(approval, mac=approver.sign(approval.signed_bytes()))
        seconds = None if approver.scripted else math.ceil(read_for)
        about = _about(approval, review.context)
        self.records.record(draft, "reply_approved", **about, decision_seconds=seconds)
        self.records.store.add_approval(approval)
        return approval

    # ------------------------------------------------------------------ send
    async def send(self, approval_id: str, approver: Approver) -> Draft:
        """Send the approved reply once. Raises ``ReplyRefused`` when nothing was sent."""
        approval, draft = self._authorised(approval_id, approver)
        try:
            context = await self._context(draft)
            found = await self._recheck(draft, approval.target, context)
            self._require_right(approver, found.doubts)  # again: it may have been taken away
            labels = _labels(found.doubts)
            may_confirm = approver.may_confirm(context, found.only_supported_skips, labels)
            _require_confirmed(approval, found.doubts, may_confirm)
            if not self._allowed(approver, context):
                raise ReplyRefused("not_a_test_target")
            self.ledger.notice_restore()
        except BaseException:  # an approval that failed once is never tried again
            self.records.store.void(approval)
            raise
        self.records.store.consume(approval, self.records.now())
        try:
            self.records.record(draft, "reply_sending", **_about(approval, context))
        except BaseException:  # no audit record, no message
            self.records.store.settle(
                draft, Outcome(S.PREPARED, "audit_failed"), {S.SENDING}, self.records.now()
            )
            raise
        may_still = partial(self._require_right, approver, approval.confirmed)
        return await self._post(draft, approval, context, may_still)

    def _authorised(self, approval_id: str, approver: Approver) -> tuple[Approval, Draft]:
        approval = self.records.store.approval(self.records.tenant_id, approval_id)
        if approval is None:
            raise ReplyRefused("no_approval")
        if not _genuine(approval, approver):
            raise ReplyRefused("approval_not_valid")
        self._require_usable(approval)
        draft = self._prepared(approval.reply_id)
        if exact_hash(draft.text or "") != approval.text_hash:
            raise ReplyRefused("text_changed")
        return approval, draft

    def _require_usable(self, approval: Approval) -> None:
        if approval.used:
            raise ReplyRefused("approval_already_used")
        if not approval.issued_at <= self.records.now() < approval.expires_at:
            raise ReplyRefused("approval_expired")

    def _require_sending(self, draft: Draft) -> None:
        """Another process may have settled this reply while this one was suspended."""
        state = self.records.draft(draft.reply_id).state
        if state != S.SENDING:
            raise ReplyRefused("no_longer_sending", f"state:{state}")

    def _prepared(self, reply_id: str) -> Draft:
        draft = self.records.draft(reply_id)
        if draft.state != S.PREPARED or draft.text is None:
            raise ReplyRefused("reply_not_prepared", f"state:{draft.state}")
        return draft

    async def _recheck(self, draft: Draft, approved: Target, context: ReplyContext) -> TextFindings:
        """The conversation is the approved one and all checks still pass; otherwise the draft is
        cancelled, because the same text would be refused again. Returns the findings."""
        reasons = await self._changes(draft, approved, context)
        found = TextFindings(())
        if not reasons:
            assert draft.text is not None
            proposal = DraftReplyProposal(
                text=draft.text,
                cited_kb_ids=list(draft.kb_ids),
                cited_template_ids=list(draft.template_ids),
            )
            reasons = await self.gate.stop_reasons(context, draft.text)
            found = await self.gate.findings(
                proposal, context, self.records.own_writing(draft.ticket_id)
            )
            reasons += found.problems
        if reasons:
            self._finish(draft, Outcome(S.CANCELLED, reasons[0]), {S.PREPARED})
            raise ReplyRefused(*reasons)
        return found

    async def _guard(self) -> EgressGuard:
        """The adapter's own rate limit, and a breaker, for this process."""
        if self._egress is None:
            caps = await self.gate.adapter.get_capabilities()
            self._egress = EgressGuards(caps.rate_limit_profile)
        return self._egress.for_key(self.records.tenant_id)

    async def _is_same_version(self, draft: Draft, approved: str, now: str) -> bool:
        """Only our own notes and the helpdesk's own recalculation are between the two."""
        reached = self.records.store.after_own_notes(draft.tenant_id, draft.ticket_id, approved)
        if now in reached:
            return True
        adapter, guard = self.gate.adapter, await self._guard()
        for version in reversed(reached):  # the newest first: fewest changes to look at
            ask = partial(is_same_version, adapter, draft.ticket_id, version, now)
            try:
                if await guard.call(ask):
                    return True
            except EgressCircuitOpenError:  # not known: nothing is sent, the draft stays
                raise ReplyRefused("helpdesk_not_available") from None
        return False

    async def _changes(self, draft: Draft, approved: Target, context: ReplyContext) -> list[str]:
        now = self.records.target(context)
        same_version = await self._is_same_version(draft, approved.version_token, now.version_token)
        checks = (
            (context.ticket_id != draft.ticket_id, "ticket_changed"),
            (now.context_token != approved.context_token, "conversation_changed"),
            (now.after_message_ref != approved.after_message_ref, "new_message"),
            (not same_version, "ticket_version_changed"),
            (now.thread_ref != approved.thread_ref, "thread_changed"),
            (now.recipient_ref != approved.recipient_ref, "recipient_changed"),
        )
        return [reason for changed, reason in checks if changed]

    async def _post(
        self,
        draft: Draft,
        approval: Approval,
        context: ReplyContext,
        may_still: Callable[[], None],
    ) -> Draft:
        port = await self.gate.port()
        refs: list[ReplyRef] = []
        request = ReplyRequest(
            ticket_id=draft.ticket_id,
            thread_ref=approval.target.thread_ref,
            recipient_ref=context.recipient_ref,  # equal to the approved one, see _changes
            text=draft.text or "",
            after_message_ref=approval.target.after_message_ref,
            expected_version=context.version_token,
            expected_context=approval.target.context_token,
            correlation_id=draft.reply_id,
            not_after=approval.expires_at,
            test_only=approval.scripted or self.config.reaches_only_test_targets,
            own_notes=self.records.own_notes(draft.ticket_id),
        )

        def still_allowed() -> None:
            """The last look at the settings, the switch, the clock, the state and the rights."""
            self._same_settings()
            self.gate.require_enabled()
            self._require_usable(approval)
            self._require_sending(draft)
            may_still()

        async def action(_correlation_id: str) -> str:
            still_allowed()
            refs.append(await port.send_customer_reply(request, still_allowed))
            return refs[-1].message_ref

        step = LedgerStep(
            key=self._key(draft),
            payload_hash=self._payload_hash(draft),
            correlation_id=draft.reply_id,
            action=action,
            lookup=self._finder(draft, refs),
        )
        refused = (*REFUSED_BEFORE_SEND, ReplyRefused)
        try:
            await self.ledger.execute(
                step, reconcile_window_sec=await self._window(), refused=refused
            )
        except Exception as exc:  # noqa: BLE001 - the ledger row says whether it may be out
            return self._after_error(draft, exc)
        return self._proven(draft, refs) if refs else await self.check(draft.reply_id)

    def _proven(self, draft: Draft, refs: list[ReplyRef]) -> Draft:
        """The helpdesk has the message, whatever was recorded meanwhile (also NOT_SENT)."""
        change = StepChange(ref=refs[-1].message_ref)
        entry = self.ledger.transition(self._key(draft), L.SUCCEEDED, _NOT_SUCCEEDED, change)
        return self._finish(draft, _outcome(entry, refs), set(S))

    def _after_error(self, draft: Draft, exc: Exception) -> Draft:
        entry = self.ledger.get(self._key(draft))
        if entry is not None and entry.status != L.FAILED:
            log.error("customer reply ended with %s: outcome unknown", type(exc).__name__)
            return self._finish(draft, Outcome(S.UNKNOWN, "outcome_unknown"), {S.SENDING})
        reasons = _reasons(exc)
        stale = isinstance(exc, StaleContextError | ReplyNotPossibleError)
        late = reasons == ("approval_expired",)  # the text is still good, the approval is not
        state = S.CANCELLED if stale and not late else S.PREPARED  # PREPARED: approve again
        self._finish(draft, Outcome(state, reasons[0]), {S.SENDING})
        raise ReplyRefused(*reasons) from None

    # ------------------------------------------------------------------ outcome
    async def check(self, reply_id: str) -> Draft:
        """Settle a reply whose outcome is open, or refresh the delivery state of a sent one, by
        looking for the message. Never sends. NOT_SENT is looked at again too."""
        draft = self.records.draft(reply_id)
        if draft.state not in (*UNSETTLED, S.SENT, S.NOT_SENT):
            return draft
        entry = self.ledger.get(self._key(draft))
        if entry is None:
            return await self._without_record(draft)
        found: list[ReplyRef] = []
        if draft.state == S.NOT_SENT:
            await self._refresh(self._finder(draft, found), draft)
            return self._proven(draft, found) if found else draft
        entry = await self._settled_entry(draft, entry, found)
        return self._finish(draft, _outcome(entry, found), (*UNSETTLED, S.SENT))

    async def _without_record(self, draft: Draft) -> Draft:
        """The process ended, or is suspended, after the approval was used and before the ledger
        step; or the step was lost, because an older database was restored. So the helpdesk is asked
        first, and only a person may say "not sent" when a record can be missing. The step is taken
        and closed here, so that a process that wakes up cannot send."""
        age = (self.records.now() - draft.updated_at).total_seconds()
        if draft.state == S.SENT or (draft.state == S.SENDING and age <= self.ledger.lease_sec):
            return draft
        found: list[ReplyRef] = []
        await self._refresh(self._finder(draft, found), draft)
        if draft.state == S.NOT_SENT and not found:
            return draft
        key = self._key(draft)
        _, claimed = self.ledger.acquire(key, self._payload_hash(draft), draft.reply_id)
        if not claimed:  # it woke up in this moment: the ledger row decides now
            return draft
        if found:
            return self._proven(draft, found)
        # UNKNOWN and AMBIGUOUS come from a record, so it is gone
        lost = draft.state != S.SENDING or self.ledger.was_restored_since(draft.updated_at)
        to = L.AMBIGUOUS if lost else L.PARTIAL_FAILURE
        return self._finish(
            draft, _outcome(self.ledger.transition(key, to, {L.PENDING}), found), UNSETTLED
        )

    async def _settled_entry(
        self, draft: Draft, entry: LedgerEntry, refs: list[ReplyRef]
    ) -> LedgerEntry:
        window = await self._window()
        # Never "aborted, safe to repeat": a customer may have the message (ADR-013 section 8).
        settings = ReconcileSettings(window, hard_abort=False)
        reconciler = WriteReconciler(self.ledger, settings, human_queue=_NoQueue())
        finder = self._finder(draft, refs)
        if entry.status == L.PENDING:
            entry = self.ledger.recover_expired(entry.key, window)
        if entry.status == L.RECONCILING:
            await reconciler.reconcile_once(entry.key, finder)
        elif entry.status == L.AMBIGUOUS:
            await reconciler.recheck_ambiguous(entry.key, finder)
        elif entry.status == L.SUCCEEDED and not refs:
            await self._refresh(finder, draft)
        return self.ledger.get(entry.key) or entry

    async def _refresh(self, finder: _Finder, draft: Draft) -> None:
        try:
            await finder(draft.reply_id)
        except AdapterError as exc:
            log.warning("delivery state not refreshed: %s", type(exc).__name__)

    def resolve(self, reply_id: str, approver: Approver, *, delivered: bool) -> Draft:
        """A person looked at the helpdesk and settles an AMBIGUOUS reply."""
        draft = self.records.draft(reply_id)
        if draft.state != S.AMBIGUOUS or approver.scripted:
            raise ReplyRefused("reply_not_ambiguous")
        self._require_right(approver, ())
        to = L.SUCCEEDED if delivered else L.FAILED
        self.ledger.transition(self._key(draft), to, {L.AMBIGUOUS})
        outcome = Outcome(S.SENT if delivered else S.NOT_SENT, "settled_by_person")
        return self._finish(draft, outcome, {S.AMBIGUOUS}, approver.approver_id)

    def cancel(self, reply_id: str, reason: str = "cancelled_by_person") -> Draft:
        draft = self._prepared(reply_id)
        return self._finish(draft, Outcome(S.CANCELLED, reason), {S.PREPARED})

    # ------------------------------------------------------------------ helpers
    def _key(self, draft: Draft) -> StepKey:
        return reply_step_key(draft.tenant_id, draft.ticket_id, draft.reply_id)

    def _payload_hash(self, draft: Draft) -> str:
        target = draft.target
        return payload_hash(
            {
                "action_type": ACTION_TYPE,
                "text_hash": draft.text_hash,
                "thread_ref": target.thread_ref,
                "recipient_ref": target.recipient_ref,
            }
        )

    async def _window(self) -> float:
        caps = await self.gate.adapter.get_capabilities()
        return float(caps.reconcile_window_sec)

    def _finder(self, draft: Draft, refs: list[ReplyRef]) -> _Finder:
        return _Finder(self, draft, refs)

    def _finish(
        self,
        draft: Draft,
        outcome: Outcome,
        from_: tuple[ReplyState, ...] | set[ReplyState],
        person: str | None = None,
    ) -> Draft:
        """Store the outcome, then audit it. The state change is never undone by a failing audit
        write: the message may already be out, so that is logged and shown instead."""
        done = self.records.store.settle(draft, outcome, from_, self.records.now())
        if done.state == draft.state and done.delivery == draft.delivery:
            return done
        entry = self.ledger.get(self._key(draft))
        try:
            self.records.record(
                done,
                f"reply_{done.state.lower()}",
                reasons=[done.reason] if done.reason else None,
                approved_by=person,
                idempotency_key=entry.key.idempotency_key if entry else None,
                ledger_status=str(entry.status) if entry else None,
                external_result_ref=done.message_ref,
            )
        except Exception as exc:  # noqa: BLE001 - see above
            log.error("audit record of a customer reply failed: %s", type(exc).__name__)
        return done


def _about(approval: Approval, context: ReplyContext) -> dict[str, object]:
    """For the audit trail: who approved, and for what kind of recipient."""
    mode = "scripted_test" if approval.scripted else "person"
    target = "test_target" if context.is_test_target else "live_customer"
    reasons = [target, *filter(None, [context.test_target_basis]), *_confirmations(approval)]
    return {"approved_by": approval.approver_id, "mode": mode, "reasons": reasons}


def _labels(doubts: Sequence[Finding]) -> tuple[str, ...]:
    return tuple(found.label for found in doubts)


def _confirmations(approval: Approval) -> list[str]:
    """Labels and counts for the audit trail; a script must not look like a person there."""
    count = len(approval.confirmed)
    if approval.confirmed_by == "test_script":
        labels = dict.fromkeys(f"doubtful:{f.label}" for f in approval.confirmed)
        return [f"confirmed_by_test_script:{count}", *labels]
    return [f"confirmed:{count}"] if count else []


def _require_answers(review: Review, approver: Approver, confirmed: Sequence[Confirmation]) -> None:
    """Every question of exactly this display was answered, in order, by somebody who may."""
    labels = _labels(review.doubts)
    may_confirm = approver.may_confirm(review.context, review.only_supported_skips, labels)
    if review.doubts and not may_confirm:
        raise ReplyRefused("doubtful_wording_needs_a_person")
    if tuple(confirmed) != review.questions:
        raise ReplyRefused("doubt_not_confirmed")


def _require_confirmed(approval: Approval, doubts: tuple[Finding, ...], may_confirm: bool) -> None:
    """The signed approval holds exactly the doubtful passages the checks find now. The draft
    stays as it is: a person can review it again."""
    if approval.rules_version != RULES_VERSION:
        raise ReplyRefused("rules_changed")
    if doubts and not may_confirm:
        raise ReplyRefused("doubtful_wording_needs_a_person")
    if approval.confirmed != doubts:
        raise ReplyRefused("doubt_not_confirmed")


def _genuine(approval: Approval, approver: Approver) -> bool:
    """Signed by this approver, over exactly these fields."""
    if approval.approver_id != approver.approver_id:
        return False
    signature = approver.sign(approval.signed_bytes())
    return hmac.compare_digest(signature.encode(), approval.mac.encode())


@dataclass(frozen=True)
class _Finder:
    """The ledger's lookup: the message by thread, sender, text hash and position."""

    sender: ReplySender
    draft: Draft
    refs: list[ReplyRef]

    async def __call__(self, _correlation_id: str) -> str | None:
        port = await self.sender.gate.port()
        lookup = ReplyLookup(
            ticket_id=self.draft.ticket_id,
            thread_ref=self.draft.target.thread_ref,
            match_hash=self.draft.match_hash,
            after_message_ref=self.draft.target.after_message_ref,
        )
        found = await port.find_customer_reply(lookup)
        if found is None:
            return None
        self.refs.append(found)
        return found.message_ref


def _outcome(entry: LedgerEntry, refs: list[ReplyRef]) -> Outcome:
    delivery = refs[-1].delivery if refs else None
    if entry.status == L.SUCCEEDED:
        state = S.DELIVERY_FAILED if delivery == "failed" else S.SENT
        return Outcome(state, _remark(refs), entry.external_result_ref, delivery)
    if entry.status == L.PARTIAL_FAILURE:  # ``_without_record`` was stopped between its two steps
        return Outcome(S.NOT_SENT, "interrupted_before_sending")
    if entry.status == L.FAILED:
        return Outcome(S.NOT_SENT, "not_sent")
    if entry.status == L.AMBIGUOUS:
        return Outcome(S.AMBIGUOUS, "check_the_helpdesk")
    return Outcome(S.UNKNOWN, "outcome_unknown")


def _remark(refs: list[ReplyRef]) -> str | None:
    """What the person must know about a message that is out."""
    if refs and refs[-1].text_changed:
        return "text_changed_by_helpdesk"
    return "somebody_wrote_meanwhile" if refs and refs[-1].crossed else None


def _reasons(exc: Exception) -> tuple[str, ...]:
    if isinstance(exc, ReplyRefused):
        return exc.reasons
    if isinstance(exc, StaleContextError):
        return ("conversation_changed",)
    if isinstance(exc, ReplyNotPossibleError):
        return (exc.reason,)
    return (str(getattr(exc, "code", type(exc).__name__)),)
