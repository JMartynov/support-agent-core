"""Stage 1A Blast-Radius Policy Engine (ADR-002).

Deterministic: Impact (topic risk from configuration) × Reversibility (Stage 1A writes only
internal notes) + stop signals. The model's self-assessed confidence is never an input.

- stop topic (proposed by the model or detected in the text), prompt injection, legal/billing
  hold, foreign ACL scope, failed grounding, an invalid proposal or a text that
  could not be checked against every configured rule in time (``text_rule_limit``),
  a ticket that the connector could not read completely (``ticket_incomplete``),
  or a ticket that could not be read or normalised at all (``ticket_unreadable``)
  → ``HITL_PAUSE`` (a warning internal note only, no reply, no status change);
- final risk MEDIUM or HIGH (topic risk from configuration, unknown topic = ``default_risk``)
  → ``HITL_PAUSE`` with reason ``topic_risk:<LEVEL>``;
- a stop topic only in the model's draft (``draft_topic:<topic>``) → ``HITL_PAUSE`` as well;
- no internal-note capability → ``BLOCK`` (nothing is written; above LOW the runner asks a person);
- LOW risk without signals → ``AUTO_INTERNAL_NOTE``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..guardrails.text_rules import NOT_ALL_READ
from ..models import PolicyDecision, RiskLevel

TICKET_UNREADABLE = "ticket_unreadable"
_RANK: Mapping[RiskLevel, int] = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}


@dataclass(frozen=True)
class PolicyRules:
    topic_risk: Mapping[str, RiskLevel] = field(default_factory=dict)
    stop_topics: frozenset[str] = frozenset(
        {"billing_refund", "licensing_transfer", "access_reset", "gdpr_delete"}
    )
    default_risk: RiskLevel = "MEDIUM"


@dataclass(frozen=True)
class PolicyInput:
    topic: str | None = None
    detected_stop_topics: tuple[str, ...] = ()
    #: Stop topics, or a gap of the rules, that only the model's draft brings in.
    draft_stop_topics: tuple[str, ...] = ()
    prompt_injection: bool = False
    legal_or_billing_hold: bool = False
    acl_scope_mismatch: bool = False
    grounding_failed: bool = False
    invalid_proposal: bool = False
    budget_exceeded: bool = False
    tool_call_refused: bool = False
    credential_pasted: bool = False
    ticket_unreadable: bool = False  # reading or normalising it raised an error
    can_write_notes: bool = True


def _max(a: RiskLevel, b: RiskLevel) -> RiskLevel:
    return a if _RANK[a] >= _RANK[b] else b


def riskier(a: RiskLevel, b: RiskLevel) -> bool:
    return _RANK[a] > _RANK[b]


def _signals(data: PolicyInput, rules: PolicyRules) -> list[tuple[str, RiskLevel]]:
    stop = sorted({*data.detected_stop_topics, *([data.topic] if data.topic else [])})
    hits: list[tuple[str, RiskLevel]] = [
        (f"stop_topic:{t}", "HIGH") for t in stop if t in rules.stop_topics
    ]
    hits += [(f"draft_topic:{t}", "HIGH") for t in data.draft_stop_topics]
    checks: tuple[tuple[bool, str, RiskLevel], ...] = (
        *((gap in data.detected_stop_topics, gap, "HIGH") for gap in NOT_ALL_READ),
        (data.ticket_unreadable, TICKET_UNREADABLE, "HIGH"),
        (data.prompt_injection, "prompt_injection", "HIGH"),
        (data.legal_or_billing_hold, "legal_or_billing_hold", "HIGH"),
        (data.acl_scope_mismatch, "acl_scope_mismatch", "MEDIUM"),
        (data.grounding_failed, "ungrounded_entities", "MEDIUM"),
        (data.invalid_proposal, "invalid_proposal_schema", "MEDIUM"),
        (data.budget_exceeded, "tool_budget_exceeded", "MEDIUM"),
        (data.tool_call_refused, "model_tool_call_refused", "HIGH"),
        (data.credential_pasted, "credential_pasted", "HIGH"),
    )
    return hits + [(reason, risk) for flag, reason, risk in checks if flag]


def topic_risk(topic: str | None, rules: PolicyRules) -> RiskLevel:
    if topic is None:  # ADR-016, decision 11: only an internal note, and other signals still count
        return "LOW"
    if topic in rules.stop_topics:
        return "HIGH"
    return rules.topic_risk.get(topic, rules.default_risk)


def decide(data: PolicyInput, rules: PolicyRules) -> PolicyDecision:
    risk = topic_risk(data.topic, rules)
    signals = _signals(data, rules)
    for _, level in signals:
        risk = _max(risk, level)
    reasons = [reason for reason, _ in signals]
    if risk != "LOW":
        reasons = reasons or [f"topic_risk:{risk}"]
    if not data.can_write_notes:
        return PolicyDecision(
            risk_level=risk, action="BLOCK", reasons=[*reasons, "no_internal_notes"]
        )
    if risk != "LOW":
        return PolicyDecision(risk_level=risk, action="HITL_PAUSE", reasons=reasons)
    return PolicyDecision(
        risk_level=risk, action="AUTO_INTERNAL_NOTE", reasons=["internal_note_only"]
    )
