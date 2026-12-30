"""Approving and applying one proposed ticket change. Used by the approver's command
only; the MCP server never imports this module.

``apply`` order: approval (signature, approver, unused, in its time) -> switches -> fresh plan (same
version, same old and new values, nothing refused) -> test target -> the approval is used up ->
audit record -> execution ledger -> one call. An unknown outcome is only looked up, never repeated.
"""

from __future__ import annotations

import hmac
import logging
import math
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from functools import partial

from saf_adapter_sdk import (
    AdapterError,
    ChangeDisplay,
    ChangeNotPossibleError,
    MetadataChangeAdapter,
    MetadataChangeDisplay,
    MetadataChangeRequest,
    MetadataPlan,
    NotFoundError,
    StaleContextError,
    TicketSystemAdapter,
    is_same_version,
)

from ..gone import TICKET_UNAVAILABLE, read_or_gone
from ..llm_router.kill_switch import OrgKillSwitch
from ..models import AuthContext
from ..reliability.ledger import (
    REFUSED_BEFORE_SEND,
    ExecutionLedger,
    KeyParts,
    LedgerEntry,
    LedgerStatus,
    LedgerStep,
    StepChange,
    StepKey,
    idempotency_key,
    payload_hash,
)
from ..reliability.reconciler import HumanReviewRequest, ReconcileSettings, WriteReconciler
from ..replies.approvers import ApproverFile, PersonApprover
from ..replies.models import ReplyRefused
from ..replies.rights import to_change
from .config import ChangesConfig
from .models import (
    UNSETTLED,
    ChangeApproval,
    ChangeDraft,
    ChangeState,
    as_json,
    from_json,
    patch_of,
)
from .store import ChangeRecords, Outcome

log = logging.getLogger(__name__)
WORKFLOW_VERSION = "saf-ticket-change-v1"
ACTION_TYPE = "ticket_change"
#: The ledger's reference of a change that is seen in the ticket.
SEEN = "seen_in_ticket"
S = ChangeState
L = LedgerStatus
_NOT_SUCCEEDED = frozenset(L) - {L.SUCCEEDED}


class ChangePort(MetadataChangeAdapter, MetadataChangeDisplay):
    """An adapter with both ports."""


@dataclass(frozen=True)
class ChangeReview:
    """What the approver is shown; an approval is bound to exactly this."""

    draft: ChangeDraft
    plan: MetadataPlan
    display: ChangeDisplay = field(repr=False)
    subject: str = field(repr=False)
    #: Field -> id -> name, of everything but people.
    names: Mapping[str, Mapping[str, str]] = field(repr=False)
    shown_at: datetime


class _NoQueue:
    """The state AMBIGUOUS is what a person sees; there is no second queue."""

    async def queue_for_human_approval(self, request: HumanReviewRequest) -> None:
        log.warning("ticket change outcome needs a person: %s", request.reason)

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        return None


def _fields(plan: MetadataPlan) -> list[str]:
    return [change.field for change in plan.changes]


def _new_values(plan: MetadataPlan, field: str) -> list[str]:
    return [change.new_value for change in plan.changes if change.field == field]


def _require_person_name(plan: MetadataPlan, display: ChangeDisplay) -> None:
    refs = _new_values(plan, "assigned_staff_ref")
    if not all(display.staff_names.get(ref, "").strip() for ref in refs):
        raise ReplyRefused("person_without_a_name")


def _require_status_name(plan: MetadataPlan, names: Mapping[str, Mapping[str, str]]) -> None:
    known = names.get("status_ref", {})
    if not all(known.get(ref, "").strip() for ref in _new_values(plan, "status_ref")):
        raise ReplyRefused("status_without_a_name")


class ChangeApplier:
    def __init__(
        self,
        adapter: TicketSystemAdapter,
        auth: AuthContext,
        kill_switch: OrgKillSwitch | None,
        records: ChangeRecords,
        ledger: ExecutionLedger,
        config: ChangesConfig,
        recheck: Callable[[], None] = lambda: None,
    ) -> None:
        """``recheck`` raises if the settings on the disk are no longer the ones in use."""
        self.adapter = adapter
        self.auth = auth
        self.kill_switch = kill_switch
        self.records = records
        self.ledger = ledger
        self.config = config
        self._recheck = recheck
        self._approvers = ApproverFile(config.approver_file)

    # ------------------------------------------------------------------ switches
    def require_enabled(self) -> None:
        """``None`` (no emergency switch file) means off."""
        self._recheck()
        switch = self.kill_switch
        if switch is None or not switch.are_ticket_changes_enabled(self.auth.tenant_id):
            raise ReplyRefused("ticket_changes_off")

    async def _port(self) -> ChangePort:
        if not (await self.adapter.get_capabilities()).metadata_apply_fields:
            raise ReplyRefused("adapter_has_no_ticket_changes")
        return self._methods()

    def _methods(self) -> ChangePort:
        """Also while the connector changes nothing: to look at an open outcome."""
        adapter = self.adapter
        both = isinstance(adapter, MetadataChangeAdapter) and isinstance(
            adapter, MetadataChangeDisplay
        )
        if not both:
            raise ReplyRefused("adapter_has_no_ticket_changes")
        return adapter  # type: ignore[return-value]  # both protocols are checked above

    def _require_fields(self, draft: ChangeDraft) -> None:
        """The list may have become shorter since the change was proposed."""
        off = [name for name in draft.fields if name not in self.config.fields]
        if off:
            raise ReplyRefused(*(f"field_not_enabled:{name}" for name in off))

    def _require_right(self, approver: PersonApprover, fields: Iterable[str]) -> None:
        """From the approver file, whatever the object says."""
        self._approvers.require(approver, to_change(fields))

    # ------------------------------------------------------------------ approve
    async def review(self, change_id: str) -> ChangeReview:
        """Load what the approver must see; refused (and cancelled) if the ticket changed."""
        draft = self._prepared(change_id)
        self.require_enabled()
        self._require_fields(draft)
        shown_at = self.records.now()
        subject = await self._subject(draft)
        plan = await self._plan(draft, draft.version_token)
        display = await (await self._port()).describe_metadata_change(draft.ticket_id, plan.changes)
        _require_person_name(plan, display)
        if not display.system_id:
            raise ReplyRefused("system_unknown")
        names = await self._names()
        _require_status_name(plan, names)
        return ChangeReview(draft, plan, display, subject, names, shown_at)

    async def _subject(self, draft: ChangeDraft) -> str:
        """The ticket is there and in scope. The change is cancelled if it is gone, not if only
        something that belongs to it was not found."""
        try:
            bundle = await read_or_gone(lambda: self.adapter.get_ticket_bundle(draft.ticket_id))
        except NotFoundError:
            if await self._is_gone(draft.ticket_id):
                self.cancel(draft.change_id, TICKET_UNAVAILABLE)
            raise
        if bundle.acl_scope is not None and bundle.acl_scope not in self.auth.acl_scopes:
            raise ReplyRefused("acl_scope_denied")
        return bundle.subject

    async def _is_gone(self, ticket_id: str) -> bool:
        """Asks for the ticket alone; the bundle also reads its messages and people."""
        try:
            await self.adapter.get_ticket_version(ticket_id)
        except NotFoundError:
            return True
        except AdapterError:  # not known, so nothing ends
            return False
        return False

    async def _names(self) -> dict[str, dict[str, str]]:
        """Names are a help, the ids decide: without them the ids are shown. Only a new status needs
        its name: it may close the ticket."""
        try:
            found = await self.adapter.list_directory_and_acl()
        except AdapterError as exc:
            log.warning("no names of groups and statuses: %s", type(exc).__name__)
            return {}
        lists = {
            "group_ref": found.groups,
            "status_ref": found.statuses,
            "priority_ref": found.priorities,
        }
        return {name: {item.ref: item.name for item in items} for name, items in lists.items()}

    async def _plan(self, draft: ChangeDraft, version: str) -> MetadataPlan:
        """The plan now. It must be the proposed one, on the same version of the ticket."""
        port = await self._port()
        plan = await port.plan_metadata_change(draft.ticket_id, patch_of(from_json(draft.changes)))
        if not await is_same_version(self.adapter, draft.ticket_id, version, plan.version_token):
            self._stale(draft, "ticket_version_changed")
        if plan.refused:  # nothing is cancelled: a person may remove the reason
            raise ReplyRefused(*plan.refused)
        if as_json(plan.changes) != draft.changes:
            self._stale(draft, "values_changed")
        return plan

    def _stale(self, draft: ChangeDraft, reason: str) -> None:
        self._finish(draft, Outcome(S.CANCELLED, reason), {S.PREPARED})
        raise ReplyRefused(reason)

    def approve(self, review: ChangeReview, approver: PersonApprover) -> ChangeApproval:
        """Record the approval of exactly the reviewed change. Changes nothing."""
        draft = self._prepared(review.draft.change_id)
        self._require_right(approver, _fields(review.plan))
        self._require_target(review.display)
        now = self.records.now()
        read_for = (now - review.shown_at).total_seconds()
        if not 0 <= read_for <= self.config.review_ttl_sec:
            raise ReplyRefused("review_expired")
        approval = ChangeApproval(
            approval_id=f"approval_{uuid.uuid4().hex}",
            change_id=draft.change_id,
            tenant_id=draft.tenant_id,
            ticket_id=draft.ticket_id,
            changes=as_json(review.plan.changes),
            version_token=review.plan.version_token,
            approver_id=approver.approver_id,
            test_target=review.display.is_test_target,
            system_id=review.display.system_id or "",
            issued_at=now,
            expires_at=now + timedelta(seconds=self.config.approval_ttl_sec),
        )
        approval = replace(approval, mac=approver.sign(approval.signed_bytes()))
        about = _about(approval, review.display)
        self.records.record(draft, "change_approved", **about, decision_seconds=math.ceil(read_for))
        self.records.store.add_approval(approval)
        return approval

    def _require_target(self, display: ChangeDisplay) -> None:
        if self.config.reaches_only_test_targets and not display.is_test_target:
            raise ReplyRefused("not_a_test_target")

    # ------------------------------------------------------------------ apply
    async def apply(self, approval_id: str, approver: PersonApprover) -> ChangeDraft:
        """Make the approved change once. Raises ``ReplyRefused`` when nothing was changed."""
        approval, draft = self._authorised(approval_id, approver)
        try:
            self.require_enabled()
            self._require_fields(draft)
            plan = await self._plan(draft, approval.version_token)
            port = await self._port()
            display = await port.describe_metadata_change(draft.ticket_id, plan.changes)
            # again: they may have been taken away
            self._require_right(approver, _fields(plan))
            self._require_target(display)
            now = (display.is_test_target, display.system_id)
            if now != (approval.test_target, approval.system_id):
                raise ReplyRefused("target_changed")
            self.ledger.notice_restore()
        except BaseException:  # an approval that failed once is never tried again
            self.records.store.void(approval)
            raise
        self.records.store.consume(approval, self.records.now())
        try:
            self.records.record(draft, "change_applying", **_about(approval, display))
        except BaseException:  # no audit record, no change
            self._settle(draft, Outcome(S.PREPARED, "audit_failed"), {S.APPLYING})
            raise
        may_still = partial(self._require_right, approver, _fields(plan))
        return await self._write(draft, approval, plan, may_still)

    def _authorised(
        self, approval_id: str, approver: PersonApprover
    ) -> tuple[ChangeApproval, ChangeDraft]:
        approval = self.records.store.approval(self.records.tenant_id, approval_id)
        if approval is None:
            raise ReplyRefused("no_approval")
        signature = approver.sign(approval.signed_bytes())
        genuine = hmac.compare_digest(signature.encode(), approval.mac.encode())
        if approval.approver_id != approver.approver_id or not genuine:
            raise ReplyRefused("approval_not_valid")
        self._require_usable(approval)
        draft = self._prepared(approval.change_id)
        same = (draft.ticket_id, draft.changes) == (approval.ticket_id, approval.changes)
        if not same:
            raise ReplyRefused("change_differs_from_approval")
        return approval, draft

    def _require_usable(self, approval: ChangeApproval) -> None:
        if approval.used:
            raise ReplyRefused("approval_already_used")
        if not approval.issued_at <= self.records.now() < approval.expires_at:
            raise ReplyRefused("approval_expired")

    def _prepared(self, change_id: str) -> ChangeDraft:
        draft = self.records.draft(change_id)
        if draft.state != S.PREPARED:
            raise ReplyRefused("change_not_prepared", f"state:{draft.state}")
        return draft

    async def _write(
        self,
        draft: ChangeDraft,
        approval: ChangeApproval,
        plan: MetadataPlan,
        may_still: Callable[[], None],
    ) -> ChangeDraft:
        port = await self._port()
        done: list[bool] = []
        request = MetadataChangeRequest(
            ticket_id=draft.ticket_id,
            changes=plan.changes,
            expected_version=plan.version_token,
            correlation_id=draft.change_id,
            not_after=approval.expires_at,
            test_only=self.config.reaches_only_test_targets,
        )

        def still_allowed() -> None:
            """The last look at the settings, the switch, the clock, the state and the rights."""
            self.require_enabled()
            self._require_usable(approval)
            state = self.records.draft(draft.change_id).state
            if state != S.APPLYING:
                raise ReplyRefused("no_longer_applying", f"state:{state}")
            may_still()

        async def action(_correlation_id: str) -> str:
            still_allowed()
            result = await port.apply_metadata_change(request, still_allowed)
            if not result.ok:
                raise RuntimeError("the adapter reports no success")  # outcome unknown
            done.append(True)
            return SEEN

        step = LedgerStep(
            key=self._key(draft),
            payload_hash=self._payload_hash(draft),
            correlation_id=draft.change_id,
            action=action,
            lookup=self._finder(draft),
        )
        refused = (*REFUSED_BEFORE_SEND, ReplyRefused)
        window = await self._window()
        try:
            await self.ledger.execute(step, reconcile_window_sec=window, refused=refused)
        except Exception as exc:  # noqa: BLE001 - the ledger row says whether it may be made
            return self._after_error(draft, exc)
        if done:  # the helpdesk confirmed it, whatever was recorded meanwhile
            change = StepChange(ref=SEEN)
            self.ledger.transition(self._key(draft), L.SUCCEEDED, _NOT_SUCCEEDED, change)
            return self._finish(draft, Outcome(S.APPLIED), set(S))
        return await self.check(draft.change_id)

    def _after_error(self, draft: ChangeDraft, exc: Exception) -> ChangeDraft:
        entry = self.ledger.get(self._key(draft))
        if entry is not None and entry.status != L.FAILED:
            log.error("ticket change ended with %s: outcome unknown", type(exc).__name__)
            return self._finish(draft, Outcome(S.UNKNOWN, "outcome_unknown"), {S.APPLYING})
        reasons = _reasons(exc)
        state = S.CANCELLED if isinstance(exc, StaleContextError) else S.PREPARED
        self._finish(draft, Outcome(state, reasons[0]), {S.APPLYING})
        raise ReplyRefused(*reasons) from None

    # ------------------------------------------------------------------ outcome
    async def check(self, change_id: str) -> ChangeDraft:
        """Settle a change whose outcome is open by looking at the ticket. Never changes it."""
        draft = self.records.draft(change_id)
        if draft.state not in UNSETTLED:
            return draft
        entry = self.ledger.get(self._key(draft))
        if entry is None:
            return await self._without_record(draft)
        entry = await self._settled_entry(draft, entry)
        states = {
            L.SUCCEEDED: (S.APPLIED, None),
            L.FAILED: (S.NOT_APPLIED, "not_applied"),
            # ``_without_record`` was stopped between its two steps.
            L.PARTIAL_FAILURE: (S.NOT_APPLIED, "interrupted_before_applying"),
            L.AMBIGUOUS: (S.AMBIGUOUS, "check_the_helpdesk"),
        }
        state, reason = states.get(entry.status, (S.UNKNOWN, "outcome_unknown"))
        return self._finish(draft, Outcome(state, reason), UNSETTLED)

    async def _without_record(self, draft: ChangeDraft) -> ChangeDraft:
        """The process ended, or is suspended, after the approval was used and before the ledger
        step; or the step was lost, because an older database was restored. Then the ticket decides,
        and if it does not show the change, a person. The step is taken and closed here, so a
        process that wakes up changes nothing."""
        age = (self.records.now() - draft.updated_at).total_seconds()
        if draft.state == S.APPLYING and age <= self.ledger.lease_sec:
            return draft
        # UNKNOWN and AMBIGUOUS come from a record, so it is gone
        lost = draft.state != S.APPLYING or self.ledger.was_restored_since(draft.updated_at)
        seen = lost and await self._is_seen(draft)
        key = self._key(draft)
        _, claimed = self.ledger.acquire(key, self._payload_hash(draft), draft.change_id)
        if not claimed:  # it woke up in this moment: the ledger row decides now
            return draft
        if seen:
            self.ledger.transition(key, L.SUCCEEDED, {L.PENDING}, StepChange(ref=SEEN))
            return self._finish(draft, Outcome(S.APPLIED), UNSETTLED)
        self.ledger.transition(key, L.AMBIGUOUS if lost else L.PARTIAL_FAILURE, {L.PENDING})
        outcome = Outcome(S.NOT_APPLIED, "interrupted_before_applying")
        if lost:
            outcome = Outcome(S.AMBIGUOUS, "check_the_helpdesk")
        return self._finish(draft, outcome, UNSETTLED)

    async def _is_seen(self, draft: ChangeDraft) -> bool:
        try:
            return await self.is_done(draft)
        except AdapterError as exc:
            log.warning("the ticket was not compared: %s", type(exc).__name__)
            return False

    async def _settled_entry(self, draft: ChangeDraft, entry: LedgerEntry) -> LedgerEntry:
        window = await self._window()
        settings = ReconcileSettings(window, hard_abort=False)  # "not seen" proves nothing
        reconciler = WriteReconciler(self.ledger, settings, human_queue=_NoQueue())
        finder = self._finder(draft)
        if entry.status == L.PENDING:
            entry = self.ledger.recover_expired(entry.key, window)
        if entry.status == L.RECONCILING:
            await reconciler.reconcile_once(entry.key, finder)
        elif entry.status == L.AMBIGUOUS:
            await reconciler.recheck_ambiguous(entry.key, finder)
        return self.ledger.get(entry.key) or entry

    def resolve(self, change_id: str, approver: PersonApprover, *, applied: bool) -> ChangeDraft:
        """A person looked at the helpdesk and settles an AMBIGUOUS change."""
        draft = self.records.draft(change_id)
        if draft.state != S.AMBIGUOUS:
            raise ReplyRefused("change_not_ambiguous")
        self._require_right(approver, draft.fields)
        self.ledger.transition(
            self._key(draft), L.SUCCEEDED if applied else L.FAILED, {L.AMBIGUOUS}
        )
        outcome = Outcome(S.APPLIED if applied else S.NOT_APPLIED, "settled_by_person")
        return self._finish(draft, outcome, {S.AMBIGUOUS}, approver.approver_id)

    def cancel(self, change_id: str, reason: str = "cancelled_by_person") -> ChangeDraft:
        return self._finish(self._prepared(change_id), Outcome(S.CANCELLED, reason), {S.PREPARED})

    # ------------------------------------------------------------------ helpers
    def _key(self, draft: ChangeDraft) -> StepKey:
        parts = KeyParts(
            draft.tenant_id, draft.ticket_id, draft.change_id, WORKFLOW_VERSION, ACTION_TYPE
        )
        return StepKey(draft.tenant_id, idempotency_key(parts), 0)

    def _payload_hash(self, draft: ChangeDraft) -> str:
        return payload_hash({"action_type": ACTION_TYPE, "changes": draft.changes})

    async def _window(self) -> float:
        return float((await self.adapter.get_capabilities()).reconcile_window_sec)

    def _finder(self, draft: ChangeDraft) -> _Finder:
        return _Finder(self, draft)

    async def is_done(self, draft: ChangeDraft) -> bool:
        """Every field has its new value. Any refusal means that something was not compared."""
        port = self._methods()
        patch = patch_of(from_json(draft.changes))
        plan = await port.plan_metadata_change(draft.ticket_id, patch)
        return not plan.changes and not plan.refused

    def _settle(
        self, draft: ChangeDraft, outcome: Outcome, from_: Collection[S]
    ) -> tuple[ChangeDraft, bool]:
        moved = self.records.store.settle(draft, outcome, from_, self.records.now())
        return self.records.draft(draft.change_id), moved

    def _finish(
        self,
        draft: ChangeDraft,
        outcome: Outcome,
        from_: Collection[S],
        person: str | None = None,
    ) -> ChangeDraft:
        """Store the outcome, then audit it. A failing audit write does not undo the state: the
        change may already be made, so that is logged instead."""
        now, moved = self._settle(draft, outcome, from_)
        if not moved or now.state == draft.state:
            return now
        entry = self.ledger.get(self._key(draft))
        try:
            self.records.record(
                now,
                f"change_{now.state.lower()}",
                reasons=[now.reason] if now.reason else None,
                approved_by=person,
                idempotency_key=entry.key.idempotency_key if entry else None,
                ledger_status=str(entry.status) if entry else None,
            )
        except Exception as exc:  # noqa: BLE001 - see above
            log.error("audit record of a ticket change failed: %s", type(exc).__name__)
        return now


def _about(approval: ChangeApproval, display: ChangeDisplay) -> dict[str, object]:
    """For the audit trail: who approved, and for what kind of target."""
    target = "test_target" if display.is_test_target else "live_ticket"
    reasons = [target, *filter(None, [display.test_target_basis])]
    return {"approved_by": approval.approver_id, "mode": "person", "reasons": reasons}


@dataclass(frozen=True)
class _Finder:
    applier: ChangeApplier
    draft: ChangeDraft

    async def __call__(self, _correlation_id: str) -> str | None:
        return SEEN if await self.applier.is_done(self.draft) else None


def _reasons(exc: Exception) -> tuple[str, ...]:
    if isinstance(exc, ReplyRefused | ChangeNotPossibleError) and exc.reasons:
        return tuple(exc.reasons)
    if isinstance(exc, StaleContextError):
        return ("ticket_version_changed",)
    return (str(getattr(exc, "code", type(exc).__name__)),)
