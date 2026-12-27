"""The memory in the automatic workflow (H-02): a finished run leaves a short summary, and the chat
shows it with the customer's other tickets. The workflow itself reads nothing from it: asking the
helpdesk for those tickets cost more than one line in a note is worth.

Everything comes from the run, so no request goes to the helpdesk.
"""

from __future__ import annotations

from ..guardrails.grounding import extract_entities, ungrounded
from ..memory.earlier import Case, EarlierCases
from .context import RunContext


def remember(ctx: RunContext, memory: EarlierCases) -> None:
    """After a run that ended with its note. A ticket that needs a person is not summarised here:
    the hand-over does that."""
    action = ctx.decision.action if ctx.decision is not None else None
    if ctx.bundle is None or ctx.outcome != "SUCCEEDED" or action != "AUTO_INTERNAL_NOTE":
        return
    case = Case(ctx.ticket_id, ctx.bundle.requester_ref, _summary(ctx), ctx.audit_seq)
    memory.keep(ctx.auth.tenant_id, case, "run")


def _summary(ctx: RunContext) -> str:
    """The model's own words, only if every id and number in them is in the ticket or in what the
    run has read."""
    if ctx.handoff is not None:  # it has passed the grounding check
        return ctx.handoff.symptom
    text = ctx.triage.summary if ctx.triage is not None else ""
    evidence = "\n".join([ctx.text, ctx.rule_text, *ctx.evidence])
    return "" if ungrounded(extract_entities(text), evidence) else text
