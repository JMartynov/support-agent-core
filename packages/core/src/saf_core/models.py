"""Typed contracts of the headless core.

Every model is a frozen Pydantic v2 model. Proposals coming from the LLM forbid unknown fields, so
a ``confidence`` field (or any other extra key) is a schema error, never a safety gate.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator
from saf_adapter_sdk import estimate_tokens

MAX_HANDOFF_TOKENS = 350
RiskLevel = Literal["LOW", "MEDIUM", "HIGH"]
PolicyAction = Literal["AUTO_INTERNAL_NOTE", "HITL_PAUSE", "BLOCK"]


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AuthContext(Frozen):
    """Verified by the middleware; the LLM can never supply or change these values."""

    tenant_id: str = Field(min_length=1, max_length=128)
    acl_scopes: tuple[str, ...] = ()
    staff_ref: str | None = None


class TicketEvent(Frozen):
    event_id: str = Field(min_length=1, max_length=128)
    ticket_id: str = Field(min_length=1, max_length=128)
    kind: Literal["ticket_created", "ticket_updated", "manual"] = "ticket_updated"
    is_agent_action: bool = False  # echo suppression: the bot's own changes never start a run


class ProposalKind(StrEnum):
    TRIAGE = "triage"
    DRAFT = "draft"
    HANDOFF = "handoff"


class TriageProposal(Frozen):
    """Validate with ``context={"allowed_topics": [...]}``: only configured topics pass."""

    kind: Literal[ProposalKind.TRIAGE] = ProposalKind.TRIAGE
    topic: str = Field(min_length=1, max_length=64)
    priority: Literal["LOW", "MEDIUM", "HIGH"] | None = None
    needs_handoff: bool = False
    summary: str = Field(default="", max_length=500)

    @field_validator("topic")
    @classmethod
    def _topic_in_allowlist(cls, value: str, info: ValidationInfo) -> str:
        allowed = (info.context or {}).get("allowed_topics")
        if allowed is None or value not in allowed:
            raise ValueError("topic is not in the configured allowlist")
        return value


class DraftReplyProposal(Frozen):
    kind: Literal[ProposalKind.DRAFT] = ProposalKind.DRAFT
    text: str = Field(min_length=1, max_length=2000)
    cited_kb_ids: list[str] = Field(default_factory=list, max_length=10)
    cited_template_ids: list[str] = Field(default_factory=list, max_length=10)


class HandoffCard(Frozen):
    """Symptom · Ruled out · Facts/IDs · Question for L2, at most ~350 tokens in total."""

    kind: Literal[ProposalKind.HANDOFF] = ProposalKind.HANDOFF
    symptom: str = Field(min_length=1, max_length=600)
    ruled_out: list[str] = Field(default_factory=list, max_length=10)
    facts: list[str] = Field(default_factory=list, max_length=12)
    question_for_l2: str = Field(min_length=1, max_length=400)

    @field_validator("facts", "ruled_out")
    @classmethod
    def _short_items(cls, value: list[str]) -> list[str]:
        if any(len(item) > 200 for item in value):
            raise ValueError("each item must be at most 200 characters")
        return value

    def render(self) -> str:
        return "\n".join(
            [
                f"Symptom: {self.symptom}",
                "Ruled out: " + ("; ".join(self.ruled_out) or "-"),
                "Facts/IDs: " + ("; ".join(self.facts) or "-"),
                f"Question for L2: {self.question_for_l2}",
            ]
        )

    def token_count(self) -> int:
        return estimate_tokens(self.render())


class GroundingVerdict(Frozen):
    passed: bool
    ungrounded_entities: list[str]
    retried: bool


class PolicyDecision(Frozen):
    risk_level: RiskLevel
    action: PolicyAction
    reasons: list[str]


class SlaFacts(Frozen):
    """Deterministic numbers and flags (No LLM Math)."""

    #: ``None``: not known. Never read it as 0 or as "not overdue".
    waiting_client_min: int | None = None
    waiting_staff_min: int | None = None
    #: The part that is certain, if the total is not known. Never the total.
    waiting_client_at_least_min: int | None = None
    waiting_staff_at_least_min: int | None = None
    #: What the messages prove. ``unanswered_*`` only with "unanswered".
    last_customer_message: Literal["answered", "unanswered", "unknown"] = "unknown"
    unanswered_since: datetime | None = None
    unanswered_min: int | None = None
    handoff_delay_min: int | None = None
    client_requested_wait: bool = False
    is_vip: bool = False
    sales_follow_up_candidate: bool = False
    is_legal_or_billing_hold: bool = False
    missing_fields: list[str] = Field(default_factory=list)


class DedupResult(Frozen):
    probable_duplicate_of: str | None = None
    cluster_id: str | None = None
    recommend_parent_incident: bool = False


Visibility = Literal["public", "internal"]


class KnowledgeHit(Frozen):
    kb_id: str
    title: str
    source_type: str
    body: str
    #: Internal until the source says otherwise: such text must not reach a customer.
    visibility: Visibility = "internal"


LedgerOutcome = Literal["SUCCEEDED", "FAILED", "AMBIGUOUS", "STALE_CONTEXT_ABORT", "SKIPPED"]


class RunOutcome(Frozen):
    """What one FSM run did; IDs and labels only (no ticket text)."""

    run_id: str
    ticket_id: str
    correlation_id: str
    final_state: str
    outcome: LedgerOutcome
    decision: PolicyDecision | None = None
    topic: str | None = None
    flags: list[str] = Field(default_factory=list)
    sla: SlaFacts | None = None
    dedup: DedupResult | None = None
    kb_ids: list[str] = Field(default_factory=list)
    grounding: GroundingVerdict | None = None
    handoff: HandoffCard | None = None
    note_id: str | None = None
    already_existed: bool = False
    error_code: str | None = None
    llm_calls: int = 0
    degraded_mode: str | None = None
    finished_at: datetime | None = None
