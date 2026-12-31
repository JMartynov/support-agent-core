"""The Mode A headless runner.

``AgentRunner.run(event, auth, reference_time)`` walks the FSM once for one ticket event and
returns a ``RunOutcome``. Reads and the single note write go through the ``ToolGateway``; the
decision is deterministic (``policy.engine``); the audit trail stores IDs and hashes only.

Every adapter call passes the adapter/tenant ``EgressGuard`` (circuit breaker, token bucket,
concurrency cap); INGEST suppresses echoes of the agent's own notes; a ticket whose data cannot
be parsed or normalised is counted and dead-lettered after the third failure instead of
stopping the queue; before the write the ticket version is checked (OCC).
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from typing import TypeVar, get_args

from saf_adapter_sdk import (
    AdapterCapabilities,
    AdapterError,
    AuthError,
    CanonicalTicketBundle,
    CapabilityNotSupportedError,
    NotFoundError,
    StaleContextError,
    TicketSystemAdapter,
    ValidationAdapterError,
)
from saf_storage_sqlite import Database

from ..config import CoreSettings
from ..dedup.engine import RULE_SUBJECT, SUBJECT, DedupEngine, clean_subject
from ..form_fields import fields_left_out, form_fields, form_lines
from ..gateway.circuit_breaker import CircuitBreakerRegistry
from ..gateway.dlq import (
    TICKET_PARSE_ERROR,
    DeadLetterQueue,
    EventRef,
    TicketParseError,
    parsing_ticket_data,
)
from ..gateway.echo_filter import EchoCheck, is_echo
from ..gateway.egress import EgressGuard, EgressGuards
from ..gateway.errors import ArticleSearchFailedError, RunTimeUpError, SwitchedOffError
from ..gateway.gateway import (
    GatewayError,
    SessionScope,
    ToolBudgetExceededError,
    ToolGateway,
)
from ..gateway.rate_limiter import RateLimiter
from ..guardrails.cut_text import PLAIN, RULES, TYPED, Reader, kinds_in, read_body, read_subject
from ..guardrails.decoding import left_out, rule_text, shown
from ..guardrails.pii_strip import Redaction, mask, strip_pii
from ..guardrails.quoted import quoted_text
from ..guardrails.rule_text import FieldSignals, field_signals, for_rules
from ..guardrails.sla_math import (
    SlaInput,
    calculate_sla_and_rules,
    extract_facts,
    text_rules_complete,
)
from ..guardrails.speaker_marks import has_marks, without_marks
from ..guardrails.text_rules import TEXT_RULE_LIMIT
from ..identity import (
    CONFIG_IDENTITY,
    RUN_DETAILS,
    ConnectorIdentity,
    articles,
    config_identity,
    configured_models,
    prompt_hash,
    ticket_hash,
)
from ..knowledge.engine import KnowledgeEngine
from ..llm_router.contracts import Purpose
from ..llm_router.kill_switch import OrgKillSwitch, env_forces_off
from ..llm_router.prompt_layout import PrefixLeakError, check_static_parts
from ..llm_router.prompts import PROMPT_VERSION, StaticPrompt
from ..llm_router.router import LLMClient, LLMError, PaidCallRefusedError
from ..memory.earlier import EarlierCases
from ..models import AuthContext, KnowledgeHit, RunOutcome, TicketEvent
from ..policy.engine import PolicyInput, decide
from ..policy.topics import detect_stop_topics, guess_topic
from ..reliability import (
    ExecutionLedger,
    ExecutionResult,
    HumanQueue,
    HumanReviewRequest,
    LedgerStatus,
    ReconcileSettings,
    StepKey,
    WriteReconciler,
)
from ..reliability.reconciler import SleepFn
from ..reliability.sent_replies import with_own_replies_marked
from ..replies.text_shape import fold
from ..telemetry.otel import SpanRecorder, pseudonymous_ref
from ..ticket_rules import agreed_topic, has_hidden_instructions, without_own_notes
from .context import RunContext
from .degrade import (
    HUMAN_REASONS,
    KILL_SWITCH_MODE,
    degrade_to_human,
    mark_ai_unavailable,
    mark_paid_refused,
    mark_prefix_leak,
    mark_switched_off,
    mark_time_up,
)
from .evidence import of_article
from .flags import configured_flags, customer_flags
from .ledger_write import (
    UNREADABLE_ACTION,
    LedgerWrite,
    apply_result,
    audit_decision_type,
    ledger_audit_fields,
    note_correlation_id,
    note_request,
    step_key,
)
from .note import SEARCH_FAILED, render_note
from .persistence import RunStore, sha256
from .proposer import Proposer
from .remember import remember
from .states import FsmState

log = logging.getLogger(__name__)

#: Adapter errors that stay until somebody changes something.
PERMANENT_ERRORS = (ValidationAdapterError, NotFoundError, AuthError)
S = FsmState
Step = Awaitable[None] | None
T = TypeVar("T")
DEAD_LETTER_REASON = "DEAD_LETTER"
NO_NOTES_REASON = "NO_INTERNAL_NOTES"


def correlation_id_for(auth: AuthContext, event: TicketEvent) -> str:
    """Marks the external note; stable for a repeated event."""
    digest = hashlib.sha256(f"{auth.tenant_id}:{event.ticket_id}:{event.event_id}".encode())
    return f"saf-{digest.hexdigest()[:24]}"


def _entry_lines(bundle: CanonicalTicketBundle, reader: Reader) -> list[tuple[str, str]]:
    people = {entry_id for entry_id, _ in without_own_notes(bundle)}
    entries = [e for e in bundle.entries if e.entry_id in people]
    return [(e.kind, read_body(bundle, e, reader)) for e in entries]


def _all_lines(bundle: CanonicalTicketBundle) -> list[tuple[str, str]]:
    people = {entry_id for entry_id, _ in without_own_notes(bundle)}
    return [(e.kind, rule_text(e.body)) for e in bundle.entries if e.entry_id in people]


def _thread(subject: str, lines: list[tuple[str, str]]) -> str:
    """The marks of the program stand only here: see ``speaker_marks``."""
    return "\n".join([f"Subject: {subject}", *(f"[{k}] {t}" for k, t in lines)])


def _shown_thread(subject: str, lines: list[tuple[str, str]]) -> Redaction:
    """What the model may see. ``shown`` may choose a decoded text, and a mark can be hidden in the
    encoding; then each message is decoded alone, so that its marks can be told from ours."""
    subject, lines = without_marks(subject), [(k, without_marks(t)) for k, t in lines]
    if not any(has_marks(rule_text(text)) for text in (subject, *(t for _, t in lines))):
        return shown(_thread(subject, lines))
    parts = [shown(text) for text in (subject, *(t for _, t in lines))]
    first, *rest = (without_marks(part.text) for part in parts)
    kinds = dict.fromkeys(kind for part in parts for kind in part.kinds)
    text = _thread(first, [(k, t) for (k, _), t in zip(lines, rest, strict=True)])
    return Redaction(text, tuple(kinds))


class AgentRunner:
    def __init__(
        self,
        adapter: TicketSystemAdapter,
        db: Database,
        settings: CoreSettings,
        llm: LLMClient | None = None,
    ) -> None:
        self.adapter = adapter
        self.settings = settings
        self.llm = llm
        self.recorder = SpanRecorder()  # replace to export spans elsewhere
        self.clock: Callable[[], float] = time.monotonic  # replace for deterministic tests
        # Execution ledger (its own clock) and the reconcile backoff's sleep; replace both
        # in tests. ``human_queue`` receives AMBIGUOUS / PARTIAL_FAILURE steps (IDs only).
        self.ledger = ExecutionLedger(db)
        self.sleep: SleepFn = asyncio.sleep
        self.human_queue: HumanQueue | None = None
        # Rate limiter port (default: in-process token bucket from the adapter's
        # rate_limit_profile) and the adapter circuit breakers; replace before the first run.
        self.rate_limiter: RateLimiter | None = None
        self.egress_breakers: CircuitBreakerRegistry[str] | None = None
        self._egress: EgressGuards | None = None
        self.dlq = DeadLetterQueue(db)
        self.knowledge = KnowledgeEngine(db)
        self.dedup = DedupEngine(db, settings.policy.cluster_rule)
        self.store = RunStore(db)
        #: ``None``: the memory is switched off.
        self.memory = EarlierCases.of(db, settings.memory)
        self._static = StaticPrompt(
            allowed_topics=settings.allowed_topics,
            read_tools=("search_verified_knowledge", "list_templates"),
            rubric=settings.rubric,
            stop_topics=tuple(settings.policy.stop_topics_high),
        )
        # The static (cached) prompt prefix must hold no per-ticket data; refused at start.
        for purpose in get_args(Purpose):
            check_static_parts(self._static.blocks(purpose))
        self.connector = ConnectorIdentity(adapter)
        #: The same for every run of this runner.
        self.identity = config_identity(
            settings,
            settings.policy.model_dump(mode="json"),
            prompt_hash(self._static),
            configured_models(llm),
        )
        #: Org AI Kill-Switch, re-read when ``core.kill_switch_file`` changes; without a file
        #: the value loaded at start applies. ``SAF_AI_ENABLED`` can switch AI off in both cases.
        self.kill_switch: OrgKillSwitch | None = None
        if settings.kill_switch_file is not None:
            self.kill_switch = OrgKillSwitch(settings.kill_switch_file)

    # ------------------------------------------------------------------ preparation
    def recorded_identity(self) -> dict[str, object]:
        return {**self.identity, **self.connector.as_dict()}

    async def _capabilities(self) -> AdapterCapabilities:
        return self.connector.noted(await self.adapter.get_capabilities())

    async def egress_guard(self, tenant_id: str) -> EgressGuard:
        """The adapter/tenant limits shared by every run of this runner."""
        if self._egress is None:
            caps = await self._capabilities()
            if self._egress is None:  # re-checked after the await: concurrent first runs share
                self._egress = EgressGuards(
                    caps.rate_limit_profile,
                    limiter=self.rate_limiter,
                    breakers=self.egress_breakers,
                )
        return self._egress.for_key(tenant_id)

    async def _guarded(self, tenant_id: str, op: Callable[[], Awaitable[T]]) -> T:
        return await (await self.egress_guard(tenant_id)).call(op)

    async def sync_knowledge(self, auth: AuthContext) -> int:
        """Load the helpdesk's approved knowledge into the tenant's FTS5 index."""
        items = await self._guarded(auth.tenant_id, self.adapter.list_knowledge)
        return self.knowledge.sync(auth.tenant_id, items)

    async def ingest_only(self, ticket_id: str, auth: AuthContext) -> None:
        """Record a ticket in ``ticket_shadow`` (pre-pass so dedup does not depend on order)."""
        bundle = await self._guarded(
            auth.tenant_id, lambda: self.adapter.get_ticket_bundle(ticket_id)
        )
        lines = _entry_lines(bundle, PLAIN)
        first = next((t for k, t in lines if k == "client"), "")
        self.dedup.record(auth.tenant_id, bundle, strip_pii(first).text)

    # ------------------------------------------------------------------ run
    async def run(
        self, event: TicketEvent, auth: AuthContext, reference_time: datetime
    ) -> RunOutcome:
        ctx = self._new_context(event, auth, reference_time)
        if event.is_agent_action:  # echo of the agent's own change: no run
            ctx.echo_suppressed = True
            return self._skip(ctx, None)
        self.store.start(ctx.run_id, auth.tenant_id, event.ticket_id, event.event_id)
        try:  # capability, DLQ and pipeline errors all close an audited run
            await self._start(ctx)
            if not ctx.stopped:
                await self._remembered(ctx)
        except Exception as exc:
            return await self._failed(ctx, exc)
        except BaseException:
            # Cancelled (also while reconciling) or interpreter exit: close and audit the run,
            # then re-raise. A RECONCILING ledger step is settled by the next event.
            ctx.outcome, ctx.error_code = "FAILED", "CANCELLED"
            log.warning("run cancelled run=%s", ctx.run_id)
            self._finish(ctx)
            raise
        return self._finish(ctx)

    async def _failed(self, ctx: RunContext, exc: Exception) -> RunOutcome:
        """Close a run that raised: OCC abort, a typed adapter/gateway/LLM failure, unparsable
        ticket data (DLQ), or an unexpected bug — recorded as FAILED (audit row +
        workflow_runs closed) and re-raised so the defect is seen, not a silent FAILED."""
        if isinstance(exc, StaleContextError):
            ctx.outcome, ctx.error_code = "STALE_CONTEXT_ABORT", "STALE_CONTEXT"
        elif isinstance(exc, AdapterError | GatewayError | LLMError):
            ctx.outcome, ctx.error_code = "FAILED", getattr(exc, "code", type(exc).__name__)
            if isinstance(exc, PERMANENT_ERRORS):
                return await self._permanent(ctx, exc)
        elif isinstance(exc, TicketParseError):
            return await self._poisoned(ctx, exc)
        else:
            ctx.outcome, ctx.error_code = "FAILED", "INTERNAL_ERROR"
            # Its message may quote the ticket; the host gets the exception itself.
            log.error("run failed unexpectedly run=%s error=%s", ctx.run_id, type(exc).__name__)
            await self._finish_and_ask(ctx)
            raise exc
        return self._finish(ctx)

    async def _start(self, ctx: RunContext) -> None:
        """Inside the run: attach the adapter/tenant guards and stop a dead-lettered event
        (only ``saf-cli dlq replay`` reopens it; the run is recorded as SKIPPED)."""
        egress = await self.egress_guard(ctx.auth.tenant_id)
        ctx.gateway = self._gateway(ctx.auth, ctx.event, ctx.reference_time, egress)
        if self.dlq.is_dead(_event_ref(ctx)):
            ctx.outcome, ctx.error_code = "SKIPPED", DEAD_LETTER_REASON
            ctx.stopped = True

    def _skip(self, ctx: RunContext, error_code: str | None) -> RunOutcome:
        """No run is started: an event flagged as the agent's own action (echo)."""
        ctx.machine.go(S.SKIPPED)
        ctx.outcome, ctx.error_code = "SKIPPED", error_code
        return self._outcome(ctx)

    async def _permanent(self, ctx: RunContext, exc: Exception) -> RunOutcome:
        """An error that a later delivery will not cure. Refused credentials stop every ticket, so
        a person is asked at the first failure, with one request key for the tenant. For the other
        errors a person is asked after ``dlq.max_attempts`` permanent errors of the ticket in a
        row, whichever they were."""
        outcome = self._finish(ctx)
        code = str(ctx.error_code)
        refused = isinstance(exc, AuthError)
        if refused or self.dlq.only_errors(
            _event_ref(ctx), {code, *_error_names(PERMANENT_ERRORS)}
        ):
            await self._queue_event(
                ctx, code if refused else "permanent", code, tenant_wide=refused
            )
        return outcome

    async def _poisoned(self, ctx: RunContext, exc: TicketParseError) -> RunOutcome:
        """The ticket data could not be parsed/normalised. The run is closed as FAILED
        (not re-raised, so the rest of the batch continues). A person is asked at every failure:
        the key is the same, so the queue keeps one request, and a queue that was down at the first
        delivery gets it at the next. The third failure dead-letters the event."""
        ctx.outcome, ctx.error_code = "FAILED", TICKET_PARSE_ERROR
        log.warning(
            "ticket data could not be processed run=%s state=%s error=%s",
            ctx.run_id,
            ctx.machine.state,
            exc.cause_type,
        )
        ref = _event_ref(ctx)
        failures = self.dlq.failures(ref)
        ctx.dead_letter = failures + 1 >= self.dlq.max_attempts
        if failures == 0 or not ctx.dead_letter:
            outcome = await self._finish_and_ask(ctx)
        else:
            ctx.human_review_reason = DEAD_LETTER_REASON
            outcome = self._finish(ctx)  # closed and audited before anyone is asked
        if ctx.dead_letter:
            await self._queue_event(ctx, "dead_letter", DEAD_LETTER_REASON)
        return outcome

    async def _finish_and_ask(self, ctx: RunContext) -> RunOutcome:
        """Safety net: a run that stopped on an unexpected error before its note was
        written may have missed a stop signal, so a person gets the ticket at the first delivery: a
        ``HITL_PAUSE`` note where the ticket could be loaded, and the human queue. Both carry the
        error code only. The run is closed and audited first; a failing audit does not stop the
        request, and nothing in the request can replace the first error."""
        writing = ctx.machine.state in (S.EXECUTE_WITH_LEDGER, S.RECONCILE)
        if not writing:  # else the note's own ledger step settles it: queue only
            ctx.decision = decide(PolicyInput(ticket_unreadable=True), self.settings.policy_rules())
        ctx.human_review_reason = ctx.error_code
        try:
            return self._finish(ctx)
        finally:
            if ctx.bundle is not None and not writing:
                await self._unreadable_note(ctx)
            await self._queue_event(ctx, "unreadable", str(ctx.human_review_reason))

    async def _unreadable_note(self, ctx: RunContext) -> None:
        """Its own ledger step: repeated deliveries write one, and a repaired run still answers."""
        try:
            request = note_request(ctx, render_note(ctx), UNREADABLE_ACTION)
            window = (await self._ledger_write()).settings.window_sec
            if not (await self._capabilities()).supports_internal_notes:
                return
            result = await ctx.gateway.write_note_with_ledger(request, self.ledger, window)
            log.info("unreadable ticket: note %s run=%s", result.status, ctx.run_id)
        except Exception as exc:  # noqa: BLE001 - the human queue is still asked
            log.error("no note for run %s: %s", ctx.run_id, type(exc).__name__)

    async def _queue_event(
        self, ctx: RunContext, kind: str, reason: str, tenant_wide: bool = False
    ) -> None:
        """Ask a human (IDs only). The key is the same for every event of the ticket, so a customer
        who writes ten more messages does not fill the queue. A failing queue is
        logged: the closed run and ``saf-cli dlq list`` still show the event."""
        tenant = ctx.auth.tenant_id
        anchor = "\n".join((kind, tenant) if tenant_wide else (kind, tenant, ctx.ticket_id))
        key = StepKey(tenant, hashlib.sha256(anchor.encode()).hexdigest(), 0)
        if self.human_queue is None:
            log.error("no human queue configured: %s for run %s", reason, ctx.run_id)
            return
        ticket = None if tenant_wide else ctx.ticket_id
        request = HumanReviewRequest(key, ctx.correlation_id, reason, ticket)
        try:
            await self.human_queue.queue_for_human_approval(request)
        except Exception as exc:  # noqa: BLE001 - the run is closed; never re-open it
            log.error("human queue failed for run %s: %s", ctx.run_id, type(exc).__name__)

    def _gateway(
        self, auth: AuthContext, event: TicketEvent, ref: datetime, egress: EgressGuard | None
    ) -> ToolGateway:
        budget = self.settings.budget()
        visibility = self.settings.knowledge_visibility
        scope = SessionScope(auth, event.ticket_id, ref, budget, self.clock, visibility, egress)
        return ToolGateway(self.adapter, self.knowledge, scope)

    def _new_context(
        self, event: TicketEvent, auth: AuthContext, reference_time: datetime
    ) -> RunContext:
        """The context starts with an unguarded gateway; ``_start`` attaches the guards."""
        return RunContext(
            event=event,
            auth=auth,
            reference_time=reference_time,
            run_id=f"run_{uuid.uuid4().hex}",
            correlation_id=correlation_id_for(auth, event),
            gateway=self._gateway(auth, event, reference_time, None),
        )

    async def _remembered(self, ctx: RunContext) -> None:
        """The run with its memory. What was kept of a ticket with hidden instructions goes
        also when the run fails."""
        memory, tenant = self.memory, ctx.auth.tenant_id
        if memory is None:
            await self._pipeline(ctx)
            return
        ctx.audit_seq = memory.audit_seq()
        try:
            await self._pipeline(ctx)
        finally:
            if ctx.prompt_injection:
                memory.forget(tenant, ctx.ticket_id)
        if not ctx.prompt_injection:
            remember(ctx, memory)

    async def _pipeline(self, ctx: RunContext) -> None:
        steps = (
            (S.INGEST, self._ingest),
            (S.NORMALIZE, self._normalize),
            (S.DEDUP_BASIC, self._dedup),
            (S.CHECK_KILL_SWITCH, self._kill_switch),
            (S.INVESTIGATE, self._investigate),
        )
        for state, step in steps:
            await self._enter(ctx, state, step)
            if ctx.stopped:
                return
        await self._model_states(ctx)
        await self._enter(ctx, S.POLICY_GATE, self._policy)
        await self._enter(ctx, S.EXECUTE_WITH_LEDGER, self._execute)
        pending = ctx.ledger_result
        if pending is not None and pending.status == LedgerStatus.RECONCILING:
            await self._enter(ctx, S.RECONCILE, self._reconcile)

    async def _model_states(self, ctx: RunContext) -> None:
        """PROPOSE and GROUNDING_VERIFY run only while the model may be called; PROPOSE may
        degrade the run to AI_UNAVAILABLE (then grounding is skipped)."""
        if not ctx.ai_active or ctx.budget_exceeded:
            return
        await self._enter(ctx, S.PROPOSE, self._propose)
        if ctx.ai_active:
            await self._enter(ctx, S.GROUNDING_VERIFY, self._ground)

    async def _enter(
        self, ctx: RunContext, state: FsmState, step: Callable[[RunContext], Step]
    ) -> None:
        if ctx.machine.state != state:
            ctx.machine.go(state)
        self.store.progress(ctx.run_id, str(state), degraded=ctx.degraded_mode is not None)
        with self.recorder.span(
            f"saf.fsm.{state.lower()}",
            request_id=ctx.run_id,
            account_ref=self._account(ctx),
            fsm_state=str(state),
            degraded_mode=ctx.degraded_mode,
        ):
            result = step(ctx)
            if inspect.isawaitable(result):
                await result

    def _account(self, ctx: RunContext) -> str:
        contact = ctx.bundle.requester_ref if ctx.bundle else None
        return pseudonymous_ref(ctx.auth.tenant_id, contact or "unknown")

    # ------------------------------------------------------------------ steps
    async def _ingest(self, ctx: RunContext) -> None:
        with parsing_ticket_data():  # Bad bundle data counts towards the DLQ
            ctx.bundle = await ctx.gateway.read("get_ticket_bundle")
            ctx.audit_events = list(await ctx.gateway.read("list_audit_events"))
        caps = await self._capabilities()
        if self._suppress_echo(ctx, caps):
            return
        if caps.supports_customer_context:
            try:
                ctx.customer = await ctx.gateway.read("get_customer_context")
            except CapabilityNotSupportedError:
                ctx.customer = None

    def _suppress_echo(self, ctx: RunContext, caps: AdapterCapabilities) -> bool:
        """A new change event whose only change is the agent's own note for the
        newest message, or a reply of this installation after it: stop after INGEST
        (0 LLM calls, 0 notes). With the answer in the ledger the run reports that note
        (SUCCEEDED, ``already_existed``); otherwise SKIPPED."""
        assert ctx.bundle is not None
        ctx.to_answer = with_own_replies_marked(self.ledger, ctx.auth.tenant_id, ctx.bundle)
        key = step_key(ctx)
        if key is None or self._redelivered(ctx):
            return False
        entry = self.ledger.get(key)
        if entry is not None and entry.status != LedgerStatus.SUCCEEDED:
            return False  # an open step (RECONCILING / AMBIGUOUS / …) is settled by the ledger
        answered = entry is not None
        check = EchoCheck(caps.bot_actor_ref, note_correlation_id(key), answered)
        if not is_echo(ctx.to_answer, ctx.audit_events, check):
            return False
        ctx.echo_suppressed = ctx.stopped = True
        ctx.outcome = "SKIPPED"
        if entry is not None:
            result = ExecutionResult(
                entry.key,
                entry.status,
                entry.correlation_id,
                external_result_ref=entry.external_result_ref,
                skipped_duplicate=True,
            )
            ctx.ledger_result = result
            apply_result(ctx, result)
        log.info("echo suppressed run=%s ticket=%s", ctx.run_id, ctx.ticket_id)
        return True

    def _redelivered(self, ctx: RunContext) -> bool:
        """A redelivered trigger event is not an echo: it replays through the ledger
        (same note, ``already_existed``)."""
        tenant, event = ctx.auth.tenant_id, ctx.event.event_id
        return self.store.delivered_before(ctx.run_id, tenant, ctx.ticket_id, event)

    def _normalize(self, ctx: RunContext) -> None:
        bundle = ctx.bundle
        assert bundle is not None
        ctx.ticket_version = bundle.version_token
        whole, gap = for_rules(bundle)
        # Only the text normalisation of the ticket's own entries counts for the DLQ;
        # errors in our PII/injection/topic/SLA code below are defects (INTERNAL_ERROR).
        with parsing_ticket_data():
            lines = _entry_lines(bundle, PLAIN)
            typed = _entry_lines(bundle, TYPED)
            rule_lines = _entry_lines(bundle, RULES)
            # The rules read everything there is, also the end of a cut text.
            whole_lines = rule_lines if whole is bundle and gap is None else _all_lines(whole)
        visible = _shown_thread(read_subject(bundle, SUBJECT), typed)
        rules_read = strip_pii(_thread(read_subject(bundle, RULE_SUBJECT), rule_lines))
        ctx.form = form_fields(bundle)
        ctx.fields_left_out = fields_left_out(bundle)
        form = tuple((without_marks(label), without_marks(value)) for label, value in ctx.form)
        ctx.text = "\n".join([visible.text, *form_lines(form)])
        ctx.rule_text = rules_read.text
        cut = kinds_in(ctx.text)  # masked before the cut
        ctx.redactions = tuple(dict.fromkeys([*visible.kinds, *rules_read.kinds, *cut]))
        client = [t for k, t in lines if k == "client"]
        ctx.our_text = strip_pii("\n".join(t for k, t in lines if k != "client")).text
        ctx.first_message = strip_pii(client[0]).text if client else ""
        fields = field_signals(bundle)
        self._signals(ctx, whole, whole_lines)
        self._read_fields(ctx, fields)
        quoted = quoted_text(whole)
        self._add_stop_topics(ctx, quoted)
        rules = self.settings.sla_rules()
        ctx.extracted_facts = extract_facts(
            "\n".join([ctx.rule_text, *form_lines(ctx.form)]), rules
        )
        read = (ctx.rule_text, ctx.client_text, fields.text, quoted)
        if not all(text_rules_complete(t, rules) for t in read):
            gap = gap or TEXT_RULE_LIMIT
        if gap is not None:
            ctx.stop_topic_hits = (*ctx.stop_topic_hits, gap)  # a person decides

    def _signals(
        self, ctx: RunContext, whole: CanonicalTicketBundle, lines: list[tuple[str, str]]
    ) -> None:
        """Topics, stop topics, injection and credentials: from the whole ticket, not the part
        that fits the size cap."""
        client = [t for k, t in lines if k == "client"]
        stripped = strip_pii("\n".join([rule_text(clean_subject(whole.subject)), *client]))
        ctx.client_text = stripped.text
        headers = "\n".join(left_out(body) for _, body in without_own_notes(whole))
        kinds = [*ctx.redactions, *stripped.kinds, *strip_pii(headers).kinds]
        ctx.redactions = tuple(dict.fromkeys(kinds))
        read = (ctx.text, ctx.rule_text, ctx.client_text)
        ctx.prompt_injection = has_hidden_instructions(whole, read)
        keywords = self.settings.policy.topic_keywords
        stop = self.settings.policy.stop_topics_high
        ctx.stop_topic_hits = detect_stop_topics(ctx.client_text, keywords, stop)
        ctx.guessed_topic = guess_topic(ctx.client_text, keywords)

    def _read_fields(self, ctx: RunContext, fields: FieldSignals) -> None:
        """Custom fields can only add a reason for a person."""
        self._add_stop_topics(ctx, fields.text)
        ctx.redactions = tuple(dict.fromkeys([*ctx.redactions, *fields.redactions]))
        ctx.prompt_injection = ctx.prompt_injection or fields.prompt_injection

    def _add_stop_topics(self, ctx: RunContext, text: str) -> None:
        policy = self.settings.policy
        found = detect_stop_topics(text, policy.topic_keywords, policy.stop_topics_high)
        ctx.stop_topic_hits = tuple(dict.fromkeys([*ctx.stop_topic_hits, *found]))

    def _dedup(self, ctx: RunContext) -> None:
        assert ctx.bundle is not None
        self.dedup.record(ctx.auth.tenant_id, ctx.bundle, ctx.first_message)
        ctx.dedup = self.dedup.evaluate(ctx.auth.tenant_id, ctx.ticket_id, ctx.auth.acl_scopes)

    def _kill_switch(self, ctx: RunContext) -> None:
        """Step 4 CHECK_KILL_SWITCH_AND_DEGRADE: the hot-reloaded switch is read for
        every run; AI off means 0 model calls and deterministic enrichment only."""
        ctx.still_on = lambda: self._ai_enabled(ctx.auth.tenant_id)
        ctx.ai_enabled = self.llm is not None and ctx.still_on()
        if not ctx.ai_enabled:
            ctx.degraded_mode = KILL_SWITCH_MODE

    def _ai_enabled(self, tenant_id: str) -> bool:
        if self.kill_switch is not None:
            return self.kill_switch.is_ai_enabled(tenant_id)
        if env_forces_off(os.environ):
            return False
        return self.settings.kill_switch.ai_enabled(tenant_id)

    async def _model_step(self, ctx: RunContext, step: Callable[[], Awaitable[None]]) -> None:
        """A model error (every upstream failed / OPEN) degrades the run to
        AI_UNAVAILABLE; the ticket continues deterministically to a human."""
        try:
            await step()
        except SwitchedOffError as exc:
            mark_switched_off(ctx, exc)
            self._compute_sla(ctx)
        except RunTimeUpError as exc:
            mark_time_up(ctx, exc)
            self._compute_sla(ctx)
        except PaidCallRefusedError as exc:  # Nothing was sent
            mark_paid_refused(ctx, exc)
            self._compute_sla(ctx)
        except LLMError as exc:
            mark_ai_unavailable(ctx, exc)
            self._compute_sla(ctx)  # the checklist follows the deterministic topic
        except PrefixLeakError as exc:  # caught before the request was sent
            mark_prefix_leak(ctx, exc)
            self._compute_sla(ctx)

    async def _investigate(self, ctx: RunContext) -> None:
        try:
            await self._search_articles(ctx)
            templates = await ctx.gateway.read("list_templates")
            ctx.template_ids = [t.template_id for t in templates]
            ctx.evidence += [mask(f"template {t.template_id}: {t.title}") for t in templates]
            if ctx.ai_active:
                rounds = self.settings.max_investigation_rounds
                await self._model_step(ctx, lambda: self._proposer(ctx).investigate(ctx, rounds))
        except ToolBudgetExceededError as exc:
            ctx.budget_exceeded, ctx.error_code = True, exc.code
        self._compute_sla(ctx)

    async def _search_articles(self, ctx: RunContext) -> None:
        try:
            hits: list[KnowledgeHit] = await ctx.gateway.read(
                "search_verified_knowledge", {"query": ctx.client_text}
            )
            ctx.kb_readable = ctx.gateway.readable_articles()
        except ArticleSearchFailedError as exc:
            ctx.kb_search_failed, ctx.error_code = True, exc.code
            ctx.evidence.append(SEARCH_FAILED)
            return
        ctx.show_articles(hits)
        ctx.kb_hits = hits
        ctx.evidence += [of_article(h.kb_id, h.title, h.body) for h in hits]

    def _proposer(self, ctx: RunContext) -> Proposer:
        assert self.llm is not None
        return Proposer(self.llm, self._static, self.recorder, self._account(ctx))

    def _compute_sla(self, ctx: RunContext) -> None:
        assert ctx.bundle is not None
        data = SlaInput(
            bundle=ctx.bundle,
            events=ctx.audit_events,
            customer=ctx.customer,
            topic=ctx.topic,
            text=ctx.client_text,
            reference_time=ctx.reference_time,
            form=ctx.form,
        )
        ctx.sla = calculate_sla_and_rules(data, self.settings.sla_rules())

    async def _propose(self, ctx: RunContext) -> None:
        await self._model_step(ctx, lambda: self._proposals(ctx))

    async def _proposals(self, ctx: RunContext) -> None:
        proposer = self._proposer(ctx)
        ctx.triage = await proposer.triage(ctx)
        if ctx.triage is None:
            ctx.invalid_proposal, ctx.error_code = True, "INVALID_PROPOSAL_SCHEMA"
            return
        rules = self.settings.policy_rules()
        ctx.agreed_topic = agreed_topic(ctx.guessed_topic, ctx.triage.topic, rules)
        self._compute_sla(ctx)  # the topic decides the mandatory-field checklist
        ctx.draft = await proposer.draft(ctx)
        handoff_required = ctx.triage.needs_handoff or ctx.escalated
        if handoff_required:
            ctx.handoff = await proposer.handoff(ctx)
        handoff_missing = handoff_required and ctx.handoff is None
        if ctx.draft is None or handoff_missing:
            ctx.invalid_proposal, ctx.error_code = True, "INVALID_PROPOSAL_SCHEMA"

    async def _ground(self, ctx: RunContext) -> None:
        await self._model_step(ctx, lambda: self._verify(ctx))

    async def _verify(self, ctx: RunContext) -> None:
        proposer = self._proposer(ctx)
        for name in ("draft", "handoff"):
            proposal = getattr(ctx, name)
            if proposal is None:
                continue
            grounded, ok = await proposer.ground(ctx, proposal)
            setattr(ctx, name, grounded)
            if not ok:
                ctx.error_code = ctx.error_code or "UNGROUNDED_ENTITIES"

    def _draft_stop_topics(self, ctx: RunContext) -> tuple[str, ...]:
        """What the draft promises or does, although the customer did not ask for it. Each reading
        on its own, as for a reply (``ReplyGate``)."""
        if ctx.draft is None:
            return ()
        policy, draft = self.settings.policy, ctx.draft.text
        found = [
            topic
            for reading in dict.fromkeys((draft, fold(draft)))
            for topic in detect_stop_topics(
                ctx.client_text, policy.topic_keywords, policy.stop_topics_high, reading
            )
        ]
        return tuple(t for t in dict.fromkeys(found) if t not in ctx.stop_topic_hits)

    async def _policy(self, ctx: RunContext) -> None:
        assert ctx.bundle is not None
        caps = await self._capabilities()
        scope = ctx.bundle.acl_scope
        acl_mismatch = scope is not None and scope not in ctx.auth.acl_scopes
        data = PolicyInput(
            topic=ctx.topic,
            detected_stop_topics=ctx.stop_topic_hits,
            draft_stop_topics=self._draft_stop_topics(ctx),
            prompt_injection=ctx.prompt_injection,
            legal_or_billing_hold=ctx.bundle.is_legal_or_billing_hold,
            acl_scope_mismatch=acl_mismatch,
            grounding_failed=ctx.grounding is not None and not ctx.grounding.passed,
            invalid_proposal=ctx.invalid_proposal,
            budget_exceeded=ctx.budget_exceeded,
            tool_call_refused=ctx.tool_call_refused,
            credential_pasted=bool(
                set(ctx.redactions) & set(self.settings.credential_redaction_kinds)
            ),
            can_write_notes=caps.supports_internal_notes,
        )
        ctx.decision = decide(data, self.settings.policy_rules())
        reason = HUMAN_REASONS.get(ctx.degraded_mode or "")
        if reason is not None:  # AI_UNAVAILABLE and the prefix guard: always a human decision
            ctx.decision = degrade_to_human(ctx.decision, reason)
        topic_flags = self.settings.policy.topic_flags
        topics = [ctx.topic, *ctx.stop_topic_hits]
        ctx.extra_flags = configured_flags(topics, acl_mismatch, topic_flags)
        ctx.extra_flags += customer_flags(ctx.customer)

    async def _ledger_write(self) -> LedgerWrite:
        caps = await self._capabilities()
        settings = ReconcileSettings.from_capabilities(caps)
        occ = caps.supports_optimistic_concurrency
        return LedgerWrite(self.ledger, settings, self.sleep, self.human_queue, occ)

    async def _execute(self, ctx: RunContext) -> None:
        assert ctx.decision is not None
        if ctx.decision.action == "BLOCK":
            ctx.outcome = "SKIPPED"
            if ctx.decision.risk_level != "LOW":  # no note can warn anybody
                ctx.human_review_reason = NO_NOTES_REASON
                await self._queue_event(ctx, "no_notes", NO_NOTES_REASON)
            return
        assert ctx.bundle is not None
        ledger_write = await self._ledger_write()
        if step_key(ctx) is None:  # no customer/staff entry left in the trimmed bundle
            await ledger_write.nothing_to_answer(ctx)
            return
        try:
            await ledger_write.execute(ctx, render_note(ctx))
        except SwitchedOffError as exc:  # nothing was sent: the note goes without the model's text
            mark_switched_off(ctx, exc)
            self._compute_sla(ctx)
            await self._policy(ctx)
            await ledger_write.execute(ctx, render_note(ctx))

    async def _reconcile(self, ctx: RunContext) -> None:
        await (await self._ledger_write()).reconcile(ctx)

    async def recover_expired_leases(self) -> list[StepKey]:
        """Start-up recovery: PENDING steps of dead workers → RECONCILING. The next
        event for the same ticket message reconciles them; none is posted again."""
        caps = await self._capabilities()
        settings = ReconcileSettings.from_capabilities(caps)
        reconciler = WriteReconciler(self.ledger, settings, sleep_fn=self.sleep)
        return reconciler.recover_expired_leases()

    # ------------------------------------------------------------------ audit + result
    def _finish(self, ctx: RunContext) -> RunOutcome:
        if ctx.machine.state != S.AUDIT_LOG:
            ctx.machine.go(S.AUDIT_LOG)
        try:
            record = self._audit_record(ctx)
            self.store.audit(ctx.auth.tenant_id, ctx.run_id, record, audit_decision_type(ctx))
        except Exception:
            # Never leave workflow_runs open: close the run, then surface the defect.
            ctx.error_code = "AUDIT_WRITE_FAILED"
            log.error("audit write failed run=%s", ctx.run_id)
            self._close(ctx)
            raise
        self._close(ctx)
        log.info("run finished run=%s ticket=%s outcome=%s", ctx.run_id, ctx.ticket_id, ctx.outcome)
        return self._outcome(ctx)

    def _close(self, ctx: RunContext) -> None:
        final = S.DEAD_LETTER if ctx.dead_letter else S.DONE
        ctx.machine.go(final)
        self.store.progress(
            ctx.run_id,
            str(final),
            cost=ctx.cost(),
            currency=ctx.currency,
            pricing_version=ctx.pricing_version,
            error_code=ctx.error_code,
            retries=ctx.retries,
            degraded=ctx.degraded_mode is not None,
            finished=datetime.now(UTC).isoformat(),
        )

    def _audit_record(self, ctx: RunContext) -> dict[str, object]:
        decision = ctx.decision
        grounding = ctx.grounding
        return {
            "ticket_id": ctx.ticket_id,
            "correlation_id": ctx.note_correlation_id,
            "outcome": ctx.outcome,
            "action": decision.action if decision else None,
            "risk_level": decision.risk_level if decision else None,
            "reasons": decision.reasons if decision else [],
            "topic": ctx.topic,
            "flags": ctx.flags(),
            "kb_ids": [h.kb_id for h in ctx.kb_hits],
            "kb_found": None if ctx.kb_readable is None else len(ctx.kb_hits),
            "kb_readable": ctx.kb_readable,
            **({"kb_search_failed": True} if ctx.kb_search_failed else {}),
            **({"fields_left_out": ctx.fields_left_out} if ctx.fields_left_out else {}),
            "redaction_kinds": list(ctx.redactions),
            "ungrounded_entity_hashes": [
                sha256(e)[:16] for e in (grounding.ungrounded_entities if grounding else [])
            ],
            "llm_calls": ctx.llm_calls,
            "prompt_version": PROMPT_VERSION if ctx.llm_calls else None,
            "degraded_mode": ctx.degraded_mode,
            "error_code": ctx.error_code,
            **ledger_audit_fields(ctx),
            CONFIG_IDENTITY: self.recorded_identity(),
            RUN_DETAILS: {
                "ticket_hash": ticket_hash(ctx.ticket_id, ctx.ticket_version),
                "articles": articles(ctx.shown_articles),
                **ctx.model_calls.as_dict(),
            },
        }

    def _outcome(self, ctx: RunContext) -> RunOutcome:
        return RunOutcome(
            run_id=ctx.run_id,
            ticket_id=ctx.ticket_id,
            correlation_id=ctx.note_correlation_id,
            final_state=str(ctx.machine.state),
            outcome=ctx.outcome,
            decision=ctx.decision,
            topic=ctx.topic,
            flags=ctx.flags(),
            sla=ctx.sla,
            dedup=ctx.dedup,
            kb_ids=[h.kb_id for h in ctx.kb_hits],
            grounding=ctx.grounding,
            handoff=ctx.handoff,
            note_id=ctx.write.note_id if ctx.write else None,
            already_existed=bool(ctx.write and ctx.write.already_existed),
            error_code=ctx.error_code,
            llm_calls=ctx.llm_calls,
            degraded_mode=ctx.degraded_mode,
            finished_at=datetime.now(UTC),
        )


def _error_names(classes: Iterable[type[BaseException]]) -> set[str]:
    """The recorded codes of these errors and of the adapters' subclasses of them."""
    names: set[str] = set()
    for one in classes:
        names |= {one.__name__, *_error_names(one.__subclasses__())}
    return names


def _event_ref(ctx: RunContext) -> EventRef:
    return EventRef(ctx.auth.tenant_id, ctx.ticket_id, ctx.event.event_id)
