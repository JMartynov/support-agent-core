"""Controlled writes (write side). Stage 1A writes internal notes only.

Order of checks for every write: verified ticket + ACL → deterministic ``correlation_id`` matches
the current ticket (else ``STALE_CONTEXT``) → kill switch → schema → Grounding Verifier against the
session's facts (``REJECTED`` with ``ungrounded_entities``, no POST) → Policy Gate → OCC version
check → the core's ``ToolGateway.write_note_with_ledger`` on the shared ``ExecutionLedger``
(PENDING with a lease before the POST, ``find_note_by_correlation_id`` before the POST, no blind
retry) and ``WriteReconciler.reconcile_once`` for an unknown outcome → ``workflow_runs`` and
the Zero-PII ``audit_trail_decisions``.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from saf_adapter_sdk import (
    AdapterCapabilities,
    AdapterError,
    MetadataPatch,
    StaleContextError,
    WriteResult,
    storable,
)
from saf_core.fsm.note import HEADER
from saf_core.gateway.errors import SwitchedOffError
from saf_core.gateway.gateway import GatewayError, NoteRequest
from saf_core.gateway.own_notes import OwnNoteUnclearError
from saf_core.guardrails.grounding import extract_entities, ungrounded, verify
from saf_core.guardrails.note_text import DRAFT_HEADING, clean_note_text
from saf_core.guardrails.sla_math import sla_note_lines
from saf_core.models import (
    DraftReplyProposal,
    HandoffCard,
    PolicyDecision,
    SlaFacts,
)
from saf_core.policy.engine import PolicyInput, decide
from saf_core.reliability import (
    ExecutionResult,
    HumanReviewRequest,
    IdempotencyPayloadMismatchError,
    InProgressError,
    LedgerError,
    LedgerStatus,
    ReconcileSettings,
    StepKey,
    WriteReconciler,
)
from saf_core.reliability.ledger import Finder

from . import customer_memory, next_action, tools_changes
from .models import PlanChange, WriteOutcome, WriteStatus
from .names import Names
from .next_action import TicketTriage
from .proposal_help import EMPTY_PROPOSAL_STEP, proposal_rejection, schema_errors, topic_choice
from .service import (
    WARNING_SUFFIX,
    McpBackend,
    TicketView,
    clean_text,
    note_payload_hash,
    own_note_search,
    sha256,
)

log = logging.getLogger(__name__)

AUDIT_WRITE_FAILED = "AUDIT_WRITE_FAILED"
#: The tool the client called. ``WriteRun.tool`` is the older name of the action: the ledger, the
#: audit trail and the notes of earlier versions are found by it, so it must not change.
NOTE_TOOL = "write_note"
NO_ACTION = "No reply was sent and no status was changed. A human decision is needed."
FINAL_STATE: Mapping[WriteStatus, str] = {
    "WRITTEN": "DONE",
    "DRY_RUN": "DONE",
    "HITL_PAUSE": "HITL_PAUSE",
    "QUEUED": "HITL_PAUSE",
    "REJECTED": "REJECTED",
    "BLOCKED": "BLOCKED",
    "STALE_CONTEXT": "STALE_CONTEXT_ABORT",
    "UNKNOWN_OUTCOME": "RECONCILE",
    "IN_PROGRESS": "IN_PROGRESS_SKIP",
    "FAILED": "FAILED",
}
NEXT_STEP: Mapping[WriteStatus, str] = {
    "WRITTEN": "Done. Do not write this note again.",
    "HITL_PAUSE": "A warning note was written; a human decides. Do not send any reply.",
    "QUEUED": "Queued for a human. Do not send any reply.",
    "DRY_RUN": "A change plan was recorded as an internal note; nothing was changed.",
    "REJECTED": "Fix the listed fields or entities; cite only facts returned by the read tools.",
    "BLOCKED": "Writing is disabled for this ticket or tenant. Tell the engineer.",
    "STALE_CONTEXT": (
        "The ticket changed. Call read_ticket without parts and use its new correlation_id."
    ),
    "UNKNOWN_OUTCOME": (  # replaced while the step is RECONCILING or AMBIGUOUS
        "The write outcome is unknown. Do not call this tool again and do not retry; ask a human "
        "to check the ticket. The correlation_id prevents a duplicate if the note was stored."
    ),
    "IN_PROGRESS": (  # replaced by in_progress_step() for a leased ledger step
        "Another call for this ticket context is still writing. Wait, then re-read the ticket; "
        "do not call this tool again now."
    ),
    "FAILED": "Nothing was written. Report the error code to the engineer; do not retry blindly.",
}
#: ``already_existed``: the note of this ticket context was written before (maybe by a colleague).
KEPT_STEP = (
    "A note for this ticket context already exists; it was kept and this content was not "
    "written. Do not call the tool again for this context; re-read the ticket after it changes."
)
EXISTING_NOTE_KEPT = "existing_note_kept"
UNCLEAR_STEP = (
    "Nothing was written. The ticket has a note of the agent's account without its mark, so it is "
    "not known whether this note was stored before. Ask the engineer to look at the ticket and, "
    "if the note is missing, to add it by hand."
)
#: Shown with a ``REJECTED`` proposal (ungrounded entities, content the Policy Gate would let
#: through) whose context already has a note. It never closes the case.
EXISTING_STEP = (
    "A note for this ticket context already exists (existing_note_id). If this proposal only "
    "repeats it, nothing more is needed. If it adds new content, fix the ungrounded entities and "
    "propose again; risky requests still go to a human."
)


def _seconds(value: float) -> int:
    return max(1, math.ceil(value))


def reconciling_step(settings: ReconcileSettings) -> str:
    """The next step while a write's outcome is unknown and its window is open (RECONCILING):
    Mode B has no background reconciler, so the client's repeated call makes the next
    lookup — it only checks and never sends the note twice."""
    first_wait = _seconds(settings.backoff_sec[0])
    window_min = max(1, math.ceil(settings.window_sec / 60))
    return (
        "The write outcome is not known yet. Call this tool again with the same arguments and "
        f"correlation_id in about {first_wait} seconds: the repeat only checks whether the note "
        "was stored and never sends it twice. Do not change the content. If it is still unknown "
        f"after about {window_min} minute(s), stop and ask a human to check the ticket."
    )


def in_progress_step(lease_sec: float) -> str:
    """The next step while another call holds the step's lease: one repeat after the
    lease time either finds the stored note or takes over the expired lease (never two POSTs)."""
    return (
        "Another call for this ticket context is still writing. Call this tool again once with "
        f"the same arguments and correlation_id after about {_seconds(lease_sec)} seconds; the "
        "repeat never sends the note twice. Do not change the content."
    )


#: The reconcile window ended without finding the note and the adapter cannot prove an abort
#: (branch B, ADR-005): the server never re-sends it; a human settles it.
WRITE_BLOCKED_AMBIGUOUS = "WRITE_BLOCKED_AMBIGUOUS"
AMBIGUOUS_STEP = (
    "The note for this ticket context may or may not have been stored, and the server will not "
    "send it again. Do not call this tool again for this context. Ask the engineer to check the "
    "ticket in the helpdesk: if the note is there, nothing more is needed; if it is missing, the "
    "engineer adds it by hand. A new customer message starts a new context."
)
#: Marker suffix of a warning note, so a later safe proposal for the same context is not mistaken
#: for one that already exists.


class Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class NoteProposal(Strict):
    """``content`` of a note of the kind ``draft``."""

    triage: TicketTriage | None = None
    draft: DraftReplyProposal | None = None
    handoff: HandoffCard | None = None

    @property
    def is_empty(self) -> bool:
        return (self.triage, self.draft, self.handoff) == (None, None, None)


#: A helpdesk reference or tag: one token, no spaces or markup (it is echoed into the note).
Ref = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]


class PatchRequest(Strict):
    """``content`` of a note of the kind ``second_level``."""

    status_ref: Ref | None = None
    priority_ref: Ref | None = None
    group_ref: Ref | None = None
    assigned_staff_ref: Ref | None = None
    tags: list[Ref] | None = Field(default=None, max_length=20)
    handoff: HandoffCard | None = None

    def refs_text(self) -> str:
        """The refs and tags, one per line (they are grounded like any other entity)."""
        refs = [getattr(self, name) or "" for name in PATCH_FIELDS]
        return "\n".join([*refs, *(self.tags or [])])

    def text(self) -> str:
        """Everything the model wrote, for the stop-topic check."""
        refs = [getattr(self, name) or "" for name in PATCH_FIELDS]
        card = self.handoff.render() if self.handoff else ""
        return "\n".join([*refs, *(self.tags or []), card])


PATCH_FIELDS = ("status_ref", "priority_ref", "group_ref", "assigned_staff_ref")


def _clean(text: str) -> str:
    return clean_note_text(text)


def _unique(items: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(items))


@dataclass
class WriteRun:
    """Bookkeeping of one write tool call (workflow_runs row, ledger, audit record)."""

    backend: McpBackend
    tool: str
    view: TicketView
    marker: str
    run_id: str = field(default_factory=lambda: f"run_{uuid.uuid4().hex}")
    topic: str | None = None
    decision: PolicyDecision | None = None
    ungrounded: list[str] = field(default_factory=list)
    content_hash: str | None = None
    #: The ledger step of the note: key, its status after the write, and the reason
    #: a human is asked (``AMBIGUOUS_WRITE_OUTCOME``), for the audit record.
    idempotency_key: str | None = None
    ledger_status: str | None = None
    human_review_reason: str | None = None
    #: The end of the audit trail before the ticket was read.
    audit_seq: int | None = None
    #: The switch is asked again directly before the note is sent.
    stops_when_off: bool = True

    def __post_init__(self) -> None:
        b = self.backend
        trigger = f"mcp:{self.tool}:{self.marker}"
        b.store.start(self.run_id, b.auth.tenant_id, self.view.bundle.ticket_id, trigger)

    @property
    def ticket_id(self) -> str:
        return self.view.bundle.ticket_id

    def finish(self, status: WriteStatus, **fields: Any) -> WriteOutcome:
        """``fields`` override the decision's action / reasons; ``final_state`` overrides the
        ``workflow_runs`` state."""
        final_state = fields.pop("final_state", None)
        d = self.decision
        defaults: dict[str, Any] = {"action": None, "risk_level": None, "reasons": []}
        if d is not None:
            defaults = {"action": d.action, "risk_level": d.risk_level, "reasons": list(d.reasons)}
        outcome = WriteOutcome(
            tool=NOTE_TOOL,
            ticket_id=self.ticket_id,
            status=status,
            correlation_id=self.view.correlation_id,
            ungrounded_entities=self.ungrounded,
            **{**defaults, "next_step": NEXT_STEP[status], **fields},
        )
        return self._record(outcome, final_state)

    def _record(self, outcome: WriteOutcome, final_state: str | None) -> WriteOutcome:
        """Close the run, then audit it. A failing audit write is logged and reported on the
        run and the outcome (``AUDIT_WRITE_FAILED``), never raised: ``guarded`` would otherwise
        finish the run again and hit the same failure. A minimal record then
        keeps the hash chain without a gap for the run."""
        b = self.backend
        state = final_state or FINAL_STATE[outcome.status]
        finished = b.now().isoformat()
        b.store.progress(self.run_id, state, error_code=_error_code(outcome), finished=finished)
        try:
            b.store.audit(b.auth.tenant_id, self.run_id, self._audit(outcome))
        except Exception as exc:  # noqa: BLE001 - the run is closed; report, do not loop
            log.error("audit record of %s failed: %s", self.tool, type(exc).__name__)
            b.store.progress(self.run_id, state, error_code=AUDIT_WRITE_FAILED, finished=finished)
            self._audit_minimal(outcome)
            reasons = [*outcome.reasons, AUDIT_WRITE_FAILED]
            return outcome.model_copy(update={"reasons": reasons})
        return outcome

    def _audit_minimal(self, outcome: WriteOutcome) -> None:
        """IDs and labels only, so the chain has an entry for every closed run. If even this
        fails, the gap is logged and ``workflow_runs`` shows it."""
        b = self.backend
        record = {
            "tool": self.tool,
            "mode": "mcp_mode_b",
            "ticket_id": self.ticket_id,
            "status": outcome.status,
            "error_code": AUDIT_WRITE_FAILED,
        }
        try:
            b.store.audit(b.auth.tenant_id, self.run_id, record)
        except Exception as exc:  # noqa: BLE001 - nothing more can be recorded; never raise
            log.error("minimal audit record of %s failed: %s", self.tool, type(exc).__name__)

    def _audit(self, outcome: WriteOutcome) -> dict[str, object]:
        """IDs, labels and hashes only (ADR-010)."""
        record: dict[str, object] = {
            "tool": self.tool,
            "mode": "mcp_mode_b",
            "ticket_id": self.ticket_id,
            "correlation_id": self.marker,
            "status": outcome.status,
            "action": outcome.action,
            "risk_level": outcome.risk_level,
            "reasons": outcome.reasons,
            "topic": self.topic,
            "redaction_kinds": list(self.view.redactions),
            "ungrounded_entity_hashes": [sha256(e)[:16] for e in self.ungrounded],
            "content_hash": self.content_hash,
            "note_id": outcome.note_id,
            "already_existed": outcome.already_existed,
            "staff_ref": self.backend.auth.staff_ref,
            "idempotency_key": self.idempotency_key,
            "ledger_status": self.ledger_status,
            "human_review_reason": self.human_review_reason,
        }
        return {**record, **self.backend.about_answer(record)}


def _error_code(outcome: WriteOutcome) -> str | None:
    ok = {"WRITTEN", "HITL_PAUSE", "QUEUED", "DRY_RUN"}
    return None if outcome.status in ok else outcome.status


@dataclass(frozen=True)
class NoteWrite:
    status: Literal["OK", "STALE_CONTEXT", "UNKNOWN_OUTCOME", "IN_PROGRESS", "FAILED"]
    note_id: str | None = None
    already_existed: bool = False
    error: str | None = None
    next_step: str | None = None  # replaces the status's default instruction


L = LedgerStatus


@dataclass
class _RunQueue:
    """Records the human-review reason on the run (audit field ``human_review_reason``). Mode B
    has no persistent human queue: the tool result's ``next_step`` tells the
    client to ask a human."""

    run: WriteRun

    async def queue_for_human_approval(self, request: HumanReviewRequest) -> None:
        self.run.human_review_reason = request.reason
        log.warning("%s for %s: reported to the MCP client", request.reason, self.run.tool)

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        if self.run.human_review_reason == request.reason:
            self.run.human_review_reason = None


async def write_note(run: WriteRun, body: str, expected_version: str | None) -> NoteWrite:
    """The single internal-note write: one ledger step per note marker."""
    backend = run.backend
    key = backend.note_step_key(run.ticket_id, run.marker)
    run.idempotency_key = key.idempotency_key
    run.content_hash = sha256(body)[:16]
    request = NoteRequest(
        key=key,
        payload_hash=note_payload_hash(run.ticket_id, run.marker),
        ticket_id=run.ticket_id,
        body=body,
        correlation_id=run.marker,  # the note anchor is unchanged
        expected_version=expected_version or run.view.bundle.version_token,
        own_note=own_note_search(
            run.view.bundle, run.marker, run.marker.removeprefix(run.view.correlation_id), body
        ),
        still_allowed=backend.ai_enabled if run.stops_when_off else None,
    )
    async with backend.marker_lock(key.idempotency_key):
        try:
            return await _ledger_write(run, request)
        except SwitchedOffError:
            _remember_status(run, key)
            raise  # nothing was sent: the caller says so, or writes without the model's text
        except (GatewayError, AdapterError, LedgerError, IdempotencyPayloadMismatchError) as exc:
            return _refused(run, key, exc)  # refused or the lookup failed: nothing was sent
        except Exception:  # noqa: BLE001 - decided by the ledger row, never a guess
            log.error("note write for %s failed unexpectedly", run.tool)
            return await _unexpected(run, key)


async def _ledger_write(run: WriteRun, request: NoteRequest) -> NoteWrite:
    backend, gateway = run.backend, run.view.gateway
    caps = await backend.capabilities()
    reconciler = backend.reconciler(caps, _RunQueue(run))
    existed = _step_exists(backend, request.key)
    if not existed:  # an existing step: no POST can follow, a SUCCEEDED one stays cached
        await _check_version(run, caps, request)
    window = reconciler.settings.window_sec
    answers: list[WriteResult] = []
    result = await gateway.write_note_with_ledger(request, backend.ledger, window, answers.append)
    _record_own_note(run, request, answers)
    result = await _settle(reconciler, result, gateway.note_finder(run.ticket_id))
    if existed and _proven_not_stored(result):
        # Branch A settled the earlier write as not stored: writing now is safe (same anchor).
        return await _ledger_write(run, request)
    # The adapter's own lookup in the POST may find a note another writer stored after ours
    # missed it (two laptops, separate databases): that note was kept, ours not written.
    adapter_kept = any(a.already_existed for a in answers)
    return _note_write(run, result, existed or adapter_kept, reconciler.settings)


def _record_own_note(run: WriteRun, request: NoteRequest, answers: Sequence[WriteResult]) -> None:
    """Our own note moved the ticket's version; a prepared reply stays valid across it."""
    desk = run.backend.replies
    if desk is None:
        return
    for answer in answers:
        if not answer.already_existed:
            desk.record_own_note(
                run.ticket_id,
                answer.note_id,
                (request.expected_version, answer.new_version),
                run.view.bundle.requester_ref,
            )


async def _check_version(run: WriteRun, caps: AdapterCapabilities, request: NoteRequest) -> None:
    """Compared before the step is leased, so a stale ticket leaves no row. A
    note another writer already stored for this context (another laptop, or a build with the
    old ledger key) is looked up first: writing it changed the ticket's version, and it must be
    returned as ``already_existed``, not as ``STALE_CONTEXT``."""
    version = request.expected_version
    if not version or not caps.supports_optimistic_concurrency:
        return
    gateway = run.view.gateway
    if await gateway.find_note(run.ticket_id, request.correlation_id) is not None:
        return  # the ledger's own lookup records it as SUCCEEDED (already_existed), no POST
    await gateway.assert_version(run.ticket_id, version)


def _step_exists(backend: McpBackend, key: StepKey) -> bool:
    """A step that may hold a write (anything but none / FAILED): it is never posted blindly."""
    entry = backend.ledger.get(key)
    return entry is not None and entry.status != L.FAILED


def _proven_not_stored(result: ExecutionResult) -> bool:
    """Branch A of the reconciler: the window ended and the lookup proved nothing was stored."""
    return result.status == L.FAILED and result.error_code == "WRITE_NOT_STORED"


async def _settle(
    reconciler: WriteReconciler, result: ExecutionResult, finder: Finder
) -> ExecutionResult:
    """ADR-005 without blocking the tool call: one lookup for an unknown outcome (RECONCILING)
    or a blocked AMBIGUOUS step; never a POST."""
    if result.status == L.RECONCILING:
        return await reconciler.reconcile_once(result.key, finder)
    if result.status == L.AMBIGUOUS and result.blocked:
        return await reconciler.recheck_ambiguous(result.key, finder)
    return result


def _note_write(
    run: WriteRun, result: ExecutionResult, existed: bool, settings: ReconcileSettings
) -> NoteWrite:
    run.ledger_status = str(result.status)
    if result.status == L.SUCCEEDED:
        already = existed or result.skipped_duplicate or result.already_existed
        return NoteWrite("OK", result.external_result_ref, already_existed=already)
    if result.status == L.RECONCILING:
        step = reconciling_step(settings)  # a re-call drives the next lookup
        return NoteWrite("UNKNOWN_OUTCOME", error="WRITE_OUTCOME_UNKNOWN", next_step=step)
    if result.status == L.AMBIGUOUS:  # window over, not found: a human decides (branch B)
        return NoteWrite("UNKNOWN_OUTCOME", error=WRITE_BLOCKED_AMBIGUOUS, next_step=AMBIGUOUS_STEP)
    return NoteWrite("FAILED", error=result.error_code or f"WRITE_{result.status}")


def _refused(run: WriteRun, key: StepKey, exc: Exception) -> NoteWrite:
    """A known failure before anything was sent, as the tool's result."""
    _remember_status(run, key)
    if isinstance(exc, StaleContextError):
        return NoteWrite("STALE_CONTEXT", error="STALE_CONTEXT")
    if isinstance(exc, InProgressError):
        step = in_progress_step(run.backend.ledger.lease_sec)
        return NoteWrite("IN_PROGRESS", error=exc.code, next_step=step)
    if isinstance(exc, IdempotencyPayloadMismatchError):
        return NoteWrite("FAILED", error="IDEMPOTENCY_PAYLOAD_MISMATCH")
    unclear = UNCLEAR_STEP if isinstance(exc, OwnNoteUnclearError) else None
    return NoteWrite(
        "FAILED", error=str(getattr(exc, "code", type(exc).__name__)), next_step=unclear
    )


async def _unexpected(run: WriteRun, key: StepKey) -> NoteWrite:
    """An unexpected error: the ledger row says whether a POST may have been sent. An open
    step (PENDING / RECONCILING / AMBIGUOUS) is an unknown outcome, never "nothing written";
    its next step follows the row, as for a normal result."""
    status = _remember_status(run, key)
    if status == L.AMBIGUOUS:
        return NoteWrite(
            "UNKNOWN_OUTCOME", error="UNEXPECTED_WRITE_ERROR", next_step=AMBIGUOUS_STEP
        )
    if status in (L.PENDING, L.RECONCILING):
        step = await _open_step(run)
        return NoteWrite("UNKNOWN_OUTCOME", error="UNEXPECTED_WRITE_ERROR", next_step=step)
    if status == L.SUCCEEDED:
        entry = run.backend.ledger.get(key)
        return NoteWrite("OK", entry.external_result_ref if entry else None)
    return NoteWrite("FAILED", error="INTERNAL_ERROR")


async def _open_step(run: WriteRun) -> str | None:
    """The re-call next step for an open row; ``None`` (the default text) if even the
    capabilities cannot be read."""
    try:
        caps = await run.backend.capabilities()
    except Exception:  # noqa: BLE001 - only the wording of the next step depends on it
        return None
    return reconciling_step(ReconcileSettings.from_capabilities(caps))


def _remember_status(run: WriteRun, key: StepKey) -> LedgerStatus | None:
    entry = run.backend.ledger.get(key)
    run.ledger_status = None if entry is None else str(entry.status)
    return None if entry is None else entry.status


def finish_write(
    run: WriteRun, written: NoteWrite, ok_status: WriteStatus, **extra: Any
) -> WriteOutcome:
    if written.status != "OK":
        step = {"next_step": written.next_step} if written.next_step else {}
        return run.finish(written.status, reasons=[r for r in (written.error,) if r], **step)
    if written.already_existed:  # honest: the earlier note stays, this content was not written
        d = run.decision
        reasons = extra.get("reasons", list(d.reasons) if d else [])
        extra = {**extra, "reasons": [*reasons, EXISTING_NOTE_KEPT], "next_step": KEPT_STEP}
    return run.finish(
        ok_status, note_id=written.note_id, already_existed=written.already_existed, **extra
    )


def _failure_code(exc: Exception) -> str:
    if isinstance(exc, ToolError):
        return str(exc).split(":", 1)[0].strip() or "TOOL_ERROR"
    return str(getattr(exc, "code", type(exc).__name__))


async def guarded(run: WriteRun, work: Awaitable[WriteOutcome]) -> WriteOutcome:
    """Once a run is open it always ends with a ``workflow_runs`` state and an audit record,
    also on an unexpected error or a cancelled call."""
    finished = False
    try:
        outcome = await work
        finished = True
        return outcome
    except SwitchedOffError:
        finished = True
        return run.finish("BLOCKED", reasons=["kill_switch"])
    except (ToolError, AdapterError, GatewayError) as exc:
        finished = True
        return run.finish("FAILED", reasons=[_failure_code(exc)])
    except Exception as exc:  # noqa: BLE001 - closed and reported, never a hanging run
        finished = True
        log.error("write tool %s failed unexpectedly: %s", run.tool, type(exc).__name__)
        return run.finish("FAILED", reasons=["INTERNAL_ERROR"])
    finally:
        if not finished:  # cancelled (or another BaseException): close the run, then re-raise
            run.finish("FAILED", reasons=["CANCELLED"])


# ------------------------------------------------------------------ shared preparation


@dataclass(frozen=True)
class WriteCall:
    """One write tool call as the client made it (identity comes from the backend)."""

    backend: McpBackend
    tool: str
    ticket_id: str
    correlation_id: str | None = None  # None: derived by the server (a hand-over)
    expected_version: str | None = None
    marker_suffix: str = ""  # one note per tool and ticket context
    kill_switch_applies: bool = True


async def open_for_write(call: WriteCall) -> tuple[WriteRun, WriteOutcome | None]:
    """Load the ticket and start the run; returns an early outcome when the write must stop."""
    backend = call.backend
    seq = None if backend.memory is None else backend.memory.audit_seq()
    view = await backend.open_to_write(call.ticket_id)
    marker = view.correlation_id + call.marker_suffix
    run = WriteRun(backend, call.tool, view, marker, audit_seq=seq)
    stale = call.correlation_id is not None and call.correlation_id != view.correlation_id
    if stale:
        return run, run.finish("STALE_CONTEXT", reasons=["correlation_id_changed"])
    if call.kill_switch_applies and not backend.ai_enabled():
        return run, run.finish("BLOCKED", reasons=["kill_switch"])
    return run, None


async def _template_lines(run: WriteRun) -> list[str]:
    templates = await run.backend.read(run.view.gateway, "list_templates")
    return [clean_text(f"template {t.template_id}: {t.title}") for t in templates]


async def draft_sources(run: WriteRun) -> str:
    """Where a draft may take its links and articles from: never from the customer's own words."""
    session = run.backend.evidence.sources(run.ticket_id)
    return "\n".join([session, run.view.our_text, *await _template_lines(run)])


async def session_evidence(run: WriteRun) -> str:
    """Facts collected in this session for the ticket, the fresh ticket and the templates."""
    lines = await _template_lines(run)
    session = run.backend.evidence.for_note(run.ticket_id)
    return "\n".join([session, run.view.evidence_text, *lines])


def ground(
    parts: Sequence[DraftReplyProposal | HandoffCard | None],
    extra: str,
    evidence: str,
    sources: str | None = None,
) -> list[str]:
    missing: list[str] = []
    for part in parts:
        if part is not None:
            missing += verify(part, evidence, sources=sources).ungrounded_entities
    missing += ungrounded(extract_entities(extra), evidence)
    return _unique(missing)


async def reject_ungrounded(
    run: WriteRun, reasons: list[str], model_text: str, proposed_topic: str | None = None
) -> WriteOutcome:
    """``REJECTED`` for ungrounded entities (grounding stays first). A note for this context may
    already exist (e.g. a new session re-proposes it without the earlier evidence): a read-only
    check tells the client so — no lease, no POST, the status stays ``REJECTED``. Content the
    Policy Gate would not pass as AUTO gets no hint: a human decides it."""
    if not await _would_be_auto(run, model_text, proposed_topic):
        return run.finish("REJECTED", reasons=reasons)
    note_id = await existing_note_id(run)
    if note_id is None:
        return run.finish("REJECTED", reasons=reasons)
    return run.finish(
        "REJECTED", reasons=reasons, existing_note_id=note_id, next_step=EXISTING_STEP
    )


async def _would_be_auto(run: WriteRun, model_text: str, proposed_topic: str | None) -> bool:
    """The gate's own classification of the rejected content, not recorded on the run."""
    caps = await run.backend.capabilities()
    topic = run.backend.riskier_topic(proposed_topic, run.view.client_text)
    decision = _policy(run, model_text, caps.supports_internal_notes, topic)
    return decision.action == "AUTO_INTERNAL_NOTE"


async def existing_note_id(run: WriteRun) -> str | None:
    """The note under the run's marker: a local SUCCEEDED step, else one guarded lookup (a
    failed lookup proves nothing and is ignored)."""
    entry = run.backend.ledger.get(run.backend.note_step_key(run.ticket_id, run.marker))
    if entry is not None and entry.status == L.SUCCEEDED:
        return entry.external_result_ref
    try:
        found = await run.view.gateway.find_note(run.ticket_id, run.marker)
    except (AdapterError, GatewayError) as exc:
        log.warning("existing-note check failed: %s", type(exc).__name__)
        return None
    return None if found is None else found.note_id


def sla_lines(sla: SlaFacts) -> list[str]:
    lines = sla_note_lines(sla)
    if sla.missing_fields:
        lines.append("Please ask in one message for: " + ", ".join(sla.missing_fields))
    return lines


# ------------------------------------------------------------------ kind draft


def _proposal_text(p: NoteProposal) -> str:
    parts = [p.triage.text() if p.triage else "", p.draft.text if p.draft else ""]
    parts.append(p.handoff.render() if p.handoff else "")
    return "\n".join(parts)


async def gate(run: WriteRun, model_text: str) -> PolicyDecision:
    """Policy Gate for every write: the ticket's signals plus stop topics in the model's text."""
    caps = await run.backend.capabilities()
    run.decision = _policy(run, model_text, caps.supports_internal_notes, run.topic)
    return run.decision


def _policy(run: WriteRun, model_text: str, can_write: bool, topic: str | None) -> PolicyDecision:
    backend = run.backend
    view = run.view
    _, text_stops = backend.stop_signals(view)
    _, proposal_stops = backend.topic_and_stop_topics(model_text)
    data = PolicyInput(
        topic=topic,
        detected_stop_topics=tuple(sorted({*text_stops, *proposal_stops})),
        prompt_injection=view.prompt_injection,
        ticket_unreadable=view.unreadable,
        legal_or_billing_hold=view.bundle.is_legal_or_billing_hold,
        credential_pasted=bool(
            set(view.redactions) & set(backend.settings.credential_redaction_kinds)
        ),
        can_write_notes=can_write,
    )
    return decide(data, backend.settings.policy_rules())


def cited_lines(draft: DraftReplyProposal) -> list[str]:
    cited = [*draft.cited_kb_ids, *draft.cited_template_ids]
    return [f"Knowledge: {_clean(kb)}" for kb in cited]


def _triage_lines(run: WriteRun, triage: TicketTriage | None, sla: SlaFacts) -> list[str]:
    if triage is None:
        return []
    lines = [f"Priority: {triage.priority}"] if triage.priority else []
    lines.append("Needs L2 handoff: " + ("yes" if triage.second_level else "no"))
    missing = [_clean(m) for m in next_action.all_missing(triage, run.view.bundle, sla)]
    lines += next_action.note_lines(triage, _clean(triage.reason), missing)
    if triage.summary:
        lines.append("Summary: " + next_action.one_line(_clean(triage.summary)))
    return lines


def warning_note(run: WriteRun, what: str) -> str:
    """The note for anything but ``AUTO_INTERNAL_NOTE``: decision facts only, no model text."""
    d = run.decision
    assert d is not None
    lines = [
        HEADER,
        f"Action: {d.action} · Risk: {d.risk_level}",
        "Reasons: " + ", ".join(d.reasons),
    ]
    if run.topic:
        lines.append(f"Topic: {run.topic}")
    return "\n".join([*lines, what, NO_ACTION])


def render_proposal_note(run: WriteRun, proposal: NoteProposal, sla: SlaFacts) -> str:
    d = run.decision
    assert d is not None
    lines = [
        HEADER,
        f"Action: {d.action} · Risk: {d.risk_level}",
        "Reasons: " + ", ".join(d.reasons),
    ]
    if run.topic:
        lines.append(f"Topic: {run.topic}")
    auto = d.action == "AUTO_INTERNAL_NOTE"
    triage_lines = _triage_lines(run, proposal.triage, sla)
    if auto and proposal.triage and proposal.triage.next_action:
        # Its line "Information" tells what is missing; a fact may also be in a file.
        sla = sla.model_copy(update={"missing_fields": []})
    lines += sla_lines(sla)
    if not auto:
        return "\n".join([*lines, NO_ACTION])
    lines += triage_lines
    if proposal.draft:
        lines += cited_lines(proposal.draft)
        lines.append(f"{DRAFT_HEADING}\n{_clean(proposal.draft.text)}")
    if proposal.handoff:
        lines.append("Handoff card for L2:\n" + _clean(proposal.handoff.render()))
    return "\n".join(lines)


UNREADABLE_TEXT = "The ticket could not be processed; its text was not checked."


async def _unreadable_warning(run: WriteRun, call: WriteCall) -> WriteOutcome:
    """Nothing can be checked against such a ticket, so nothing of the model is kept."""
    if (await gate(run, "")).action == "BLOCK":
        return run.finish("BLOCKED")
    run.marker += WARNING_SUFFIX
    written = await write_note(run, warning_note(run, UNREADABLE_TEXT), call.expected_version)
    return finish_write(run, written, "HITL_PAUSE")


async def propose_note(call: WriteCall, proposal_json: Mapping[str, Any]) -> WriteOutcome:
    run, early = await open_for_write(call)
    if early is not None:
        return early
    return await guarded(run, _propose(run, call, storable(proposal_json)))


async def _propose(
    run: WriteRun, call: WriteCall, proposal_json: Mapping[str, Any]
) -> WriteOutcome:
    backend = call.backend
    try:
        context = {"allowed_topics": backend.settings.allowed_topics}
        proposal = NoteProposal.model_validate(dict(proposal_json), context=context)
    except ValidationError as exc:
        choice = topic_choice(backend.settings.policy, proposal_json)
        return run.finish("REJECTED", **proposal_rejection(exc, choice, NEXT_STEP["REJECTED"]))
    if proposal.is_empty:
        return run.finish("REJECTED", reasons=["empty_proposal"], next_step=EMPTY_PROPOSAL_STEP)
    if run.view.unreadable:
        return await _unreadable_warning(run, call)
    evidence = await session_evidence(run)
    written_by_model = proposal.triage.text() if proposal.triage else ""
    sources = await draft_sources(run) if proposal.draft else None
    parts = (proposal.draft, proposal.handoff)
    run.ungrounded = ground(parts, written_by_model, evidence, sources)
    proposed = proposal.triage.topic if proposal.triage else None
    if run.ungrounded:
        text = _proposal_text(proposal)
        return await reject_ungrounded(run, ["ungrounded_entities"], text, proposed)
    run.topic = backend.riskier_topic(proposed, run.view.client_text)
    return await _write_proposal(run, call, proposal)


async def _write_proposal(run: WriteRun, call: WriteCall, proposal: NoteProposal) -> WriteOutcome:
    """The proposal is grounded; the policy decides how much of it the note may hold."""
    decision = await gate(run, _proposal_text(proposal))
    if decision.action == "BLOCK":
        return run.finish("BLOCKED")
    auto = decision.action == "AUTO_INTERNAL_NOTE"
    if not auto:
        run.marker += WARNING_SUFFIX
    sla = await call.backend.sla(run.view, run.topic)
    if auto and proposal.triage:
        # On a risky ticket nothing is refused: the warning note must be written.
        wrong = next_action.problems(proposal.triage, run.view.bundle, sla)
        if wrong:
            return _contradiction(run, wrong)
    written = await write_note(run, render_proposal_note(run, proposal, sla), call.expected_version)
    outcome = finish_write(run, written, "WRITTEN" if auto else "HITL_PAUSE")
    text = customer_memory.summary_of(proposal.handoff, proposal.triage)
    customer_memory.keep(run, outcome, text, "run")
    if outcome.status not in ("WRITTEN", "HITL_PAUSE") or outcome.already_existed:
        return outcome
    same = next_action.same_in_chat(proposal.triage, decided_by_person=not auto)
    return outcome.model_copy(update={"next_step": outcome.next_step + same})


def _contradiction(run: WriteRun, wrong: list[str]) -> WriteOutcome:
    return run.finish(
        "REJECTED",
        action=None,
        risk_level=None,
        reasons=["next_action_contradiction"],
        errors=sorted({line.split(":", 1)[0] for line in wrong}),
        error_details=wrong,
    )


# ------------------------------------------------------------------ kind second_level


def change_plan(run: WriteRun, patch: PatchRequest) -> list[PlanChange]:
    bundle = run.view.bundle
    plan = []
    for name in PATCH_FIELDS:
        proposed = getattr(patch, name)
        current = getattr(bundle, name)
        if proposed is not None and proposed != current:
            plan.append(PlanChange(field=name, current=current, proposed=_clean(proposed)))
    if patch.tags:
        plan.append(PlanChange(field="tags", current=None, proposed=_clean(", ".join(patch.tags))))
    return plan


def render_plan_note(plan: Sequence[PlanChange], patch: PatchRequest, names: Names) -> str:
    lines = [HEADER, "Metadata change plan (dry run) — recommendation only; nothing was changed."]
    for c in plan:
        current = names.with_name(c.field, c.current) if c.current else "-"
        lines.append(f"- {c.field}: {current} -> {names.with_name(c.field, c.proposed)}")
    if patch.handoff:
        lines.append("Handoff card for L2:\n" + _clean(patch.handoff.render()))
    return "\n".join(lines)


async def submit_metadata(call: WriteCall, patch_json: Mapping[str, Any]) -> WriteOutcome:
    """Nothing in the ticket is changed: the plan is returned and recorded as a note."""
    run, early = await open_for_write(call)
    if early is not None:
        return early
    return await guarded(run, _submit(run, call, storable(patch_json)))


async def _plan_warning(run: WriteRun, call: WriteCall, plan: list[PlanChange]) -> WriteOutcome:
    """A warning note only (no plan, no card); the validated plan goes back to the caller."""
    run.marker += WARNING_SUFFIX
    what = "A metadata change or handoff was proposed; it needs a human decision."
    written = await write_note(run, warning_note(run, what), call.expected_version)
    return finish_write(run, written, "HITL_PAUSE", plan=plan)


async def _submit(run: WriteRun, call: WriteCall, patch_json: Mapping[str, Any]) -> WriteOutcome:
    try:
        patch = PatchRequest.model_validate(dict(patch_json))
    except ValidationError as exc:
        return run.finish("REJECTED", reasons=["invalid_patch_schema"], **schema_errors(exc))
    if run.view.unreadable:
        return await _unreadable_warning(run, call)
    named = _with_engineer(run, patch)
    if named is None:
        return run.finish("REJECTED", reasons=["staff_ref_not_configured"])
    return await _submit_patch(run, call, named)


def _with_engineer(run: WriteRun, patch: PatchRequest) -> PatchRequest | None:
    """ "me" becomes the engineer's id; ``None``: it is not configured."""
    if run.backend.changes is None or patch.assigned_staff_ref != tools_changes.ME:
        return patch
    engineer = run.backend.auth.staff_ref
    if engineer is None:
        return None
    return patch.model_copy(update={"assigned_staff_ref": engineer})


async def _submit_patch(run: WriteRun, call: WriteCall, patch: PatchRequest) -> WriteOutcome:
    plan = change_plan(run, patch)
    if not plan and patch.handoff is None:
        return run.finish("REJECTED", reasons=["empty_patch"])
    run.ungrounded = ground((patch.handoff,), patch.refs_text(), await session_evidence(run))
    if run.ungrounded:
        return await reject_ungrounded(run, ["ungrounded_entities"], patch.text())
    run.topic = call.backend.riskier_topic(None, run.view.client_text)
    decision = await gate(run, patch.text())
    if decision.action == "BLOCK":
        return run.finish("BLOCKED")
    if decision.action != "AUTO_INTERNAL_NOTE":
        warned = await _plan_warning(run, call, plan)
        return await _with_change(run, patch, warned, "HITL_PAUSE")
    body = render_plan_note(plan, patch, await run.backend.names() or Names())
    written = await write_note(run, body, call.expected_version)
    outcome = finish_write(
        run, written, "DRY_RUN", plan=plan, reasons=["dry_run_plan"], action="DRY_RUN"
    )
    customer_memory.keep(run, outcome, customer_memory.summary_of(patch.handoff), "handover")
    return await _with_change(run, patch, outcome, "DRY_RUN")


async def _with_change(
    run: WriteRun, patch: PatchRequest, outcome: WriteOutcome, noted: WriteStatus
) -> WriteOutcome:
    """After the note, because the note moves the ticket's version. A person decides on
    a risky ticket too; the approval screen names the reasons."""
    backend = run.backend
    if backend.changes is None:
        return outcome
    if outcome.status != noted or not outcome.plan:
        return outcome
    fields = {name: getattr(patch, name) for name in (*PATCH_FIELDS, "tags")}
    wanted = MetadataPatch.model_validate(fields)
    warnings = list(run.decision.reasons) if noted == "HITL_PAUSE" and run.decision else []
    step = await tools_changes.propose(backend, run.ticket_id, wanted, warnings)
    if noted == "HITL_PAUSE" or outcome.already_existed:
        step = f"{outcome.next_step} {step}"
    return outcome.model_copy(update={"next_step": step})
