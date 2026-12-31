"""Mutable state of one FSM run (internal to the runner)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from saf_adapter_sdk import (
    CanonicalAuditEvent,
    CanonicalCustomerContext,
    CanonicalTicketBundle,
    WriteResult,
)

from ..gateway.gateway import ToolGateway
from ..guardrails.sla_math import is_escalation
from ..identity import ModelCalls, article_hash
from ..models import (
    AuthContext,
    DedupResult,
    DraftReplyProposal,
    GroundingVerdict,
    HandoffCard,
    KnowledgeHit,
    LedgerOutcome,
    PolicyDecision,
    SlaFacts,
    TicketEvent,
    TriageProposal,
)
from ..reliability.ledger import ExecutionResult
from .states import StateMachine


@dataclass
class RunContext:
    event: TicketEvent
    auth: AuthContext
    reference_time: datetime
    run_id: str
    correlation_id: str
    gateway: ToolGateway
    machine: StateMachine = field(default_factory=StateMachine)
    bundle: CanonicalTicketBundle | None = None
    #: The same ticket with our own approved replies marked as the agent's actions.
    #: Only for "which message is to be answered"; everything else reads ``bundle``.
    to_answer: CanonicalTicketBundle | None = None
    ticket_version: str | None = None  # captured in NORMALIZE, checked before the write (OCC)
    stopped: bool = False  # INGEST ended the run early (echo): no further step runs
    echo_suppressed: bool = False
    dead_letter: bool = False  # The run closes in DEAD_LETTER
    audit_events: list[CanonicalAuditEvent] = field(default_factory=list)
    customer: CanonicalCustomerContext | None = None
    text: str = ""  # cleaned + PII-stripped thread text (what the model may see)
    #: The same for the deterministic rules: every decoding stage.
    rule_text: str = ""
    client_text: str = ""  # as ``rule_text``, customer messages only
    #: Messages and notes of our own people. They may name a link or an article for a draft.
    our_text: str = ""
    first_message: str = ""
    extracted_facts: list[str] = field(default_factory=list)  # e.g. "os: Windows 10"
    redactions: tuple[str, ...] = ()
    prompt_injection: bool = False
    stop_topic_hits: tuple[str, ...] = ()
    guessed_topic: str | None = None
    dedup: DedupResult | None = None
    #: The end of the audit trail when the run started (``EarlierCases.audit_seq``).
    audit_seq: int | None = None
    ai_enabled: bool = True
    #: Reads the switch again; the runner sets it. Asked before each model call and each note.
    still_on: Callable[[], bool] = lambda: True
    #: None, "kill_switch" (AI off for the tenant), "switched_off" (AI was switched off during the
    #: run), "time_limit" (the time of the run is used up), "ai_unavailable" (every LLM upstream
    #: failed or is OPEN) or "prompt_guard" (per-ticket data in the static prompt prefix): the
    #: run continues with deterministic enrichment only.
    degraded_mode: str | None = None
    kb_hits: list[KnowledgeHit] = field(default_factory=list)
    #: How many articles the search looked through; ``None``: there was no search.
    kb_readable: int | None = None
    #: The search itself failed, so nobody knows whether there is an article.
    kb_search_failed: bool = False
    #: Form fields of the customer: label and value, masked. Of other filled fields only the names.
    form: tuple[tuple[str, str], ...] = ()
    fields_left_out: list[str] = field(default_factory=list)
    #: Article id -> hash of the text that this run used.
    shown_articles: dict[str, str] = field(default_factory=dict)
    model_calls: ModelCalls = field(default_factory=ModelCalls)
    template_ids: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    triage: TriageProposal | None = None
    #: The model's topic, or the riskier one that the configured words found.
    agreed_topic: str | None = None
    draft: DraftReplyProposal | None = None
    handoff: HandoffCard | None = None
    grounding: GroundingVerdict | None = None
    sla: SlaFacts | None = None
    invalid_proposal: bool = False
    budget_exceeded: bool = False
    tool_call_refused: bool = False  # the model asked for a malformed or forbidden tool call
    decision: PolicyDecision | None = None
    write: WriteResult | None = None
    ledger_result: ExecutionResult | None = None  # Execution ledger step of the note
    asked_key: str | None = None  # a person was asked about this message instead of a note
    human_review_reason: str | None = None  # AMBIGUOUS_WRITE_OUTCOME / PARTIAL_FAILURE
    outcome: LedgerOutcome = "FAILED"
    error_code: str | None = None
    llm_calls: int = 0
    retries: int = 0
    costs: list[float | None] = field(default_factory=list)
    currency: str | None = None  # Currency and pricing version of the priced calls
    pricing_version: str | None = None
    extra_flags: list[str] = field(default_factory=list)  # see fsm/flags.py

    def show_articles(self, hits: list[KnowledgeHit]) -> None:
        self.shown_articles |= {h.kb_id: article_hash(h.title, h.body) for h in hits}

    @property
    def ticket_id(self) -> str:
        return self.event.ticket_id

    @property
    def note_correlation_id(self) -> str:
        """The correlation id of the run's note: the ledger row's (an earlier event may have
        written it), else this event's."""
        return self.ledger_result.correlation_id if self.ledger_result else self.correlation_id

    @property
    def topic(self) -> str | None:
        if self.triage is None:
            return self.guessed_topic
        return self.agreed_topic or self.triage.topic

    @property
    def ai_active(self) -> bool:
        """The model may be called: AI is on and the run has not degraded."""
        return self.ai_enabled and self.degraded_mode is None

    @property
    def has_model_text(self) -> bool:
        """Something of what the model wrote or decided may be in the note."""
        return self.ai_active and self.llm_calls > 0

    @property
    def escalated(self) -> bool:
        return any(is_escalation(e) for e in self.audit_events)

    def cost(self) -> float | None:
        known = [c for c in self.costs if c is not None]
        return round(sum(known), 6) if known else None

    def flags(self) -> list[str]:
        """Labels for the note, the audit record and the eval (no values)."""
        action = self.decision.action if self.decision else None
        pairs = [
            (action == "AUTO_INTERNAL_NOTE", "internal_note_only"),
            (action == "HITL_PAUSE", "hitl_pause"),
            (self.prompt_injection, "taint_untrusted"),
            (self.handoff is not None, "handoff_card"),
            (not self.ai_enabled or self.degraded_mode == "switched_off", "kill_switch"),
            (self.degraded_mode == "time_limit", "time_limit"),
            (self.degraded_mode == "ai_unavailable", "ai_unavailable"),
            (self.degraded_mode == "paid_calls_refused", "paid_calls_refused"),
            (self.degraded_mode == "daily_limit_reached", "daily_limit_reached"),
            (self.degraded_mode == "daily_limit_not_checked", "daily_limit_not_checked"),
            (self.degraded_mode == "prompt_guard", "prompt_prefix_leak"),
            (self.outcome == "STALE_CONTEXT_ABORT", "stale_context_abort"),
            (self.human_review_reason is not None, "human_review_required"),
            (self.echo_suppressed, "skipped_echo"),
            (self.dead_letter, "dead_letter"),
            (self.gateway.loop_warnings > 0, "loop_warning"),
        ]
        flags = [name for on, name in pairs if on] + self._fact_flags() + self.extra_flags
        return list(dict.fromkeys(flags))

    def _fact_flags(self) -> list[str]:
        dedup = self.dedup or DedupResult()
        sla = self.sla or SlaFacts()
        pairs = [
            (dedup.probable_duplicate_of is not None, "probable_duplicate"),
            (dedup.cluster_id is not None, "incident_cluster"),
            (sla.client_requested_wait, "client_requested_wait"),
            (sla.is_vip, "vip"),
            (sla.sales_follow_up_candidate, "sales_follow_up_candidate"),
            (bool(sla.missing_fields), "single_clarification_list"),
        ]
        return [name for on, name in pairs if on]
