"""Internal note text (Stage 1A: the only write). Plain text, no Markdown images, no raw PII.

An ``AUTO_INTERNAL_NOTE`` carries triage, knowledge links, deterministic facts and the staff-only
draft. A ``HITL_PAUSE`` note is a warning: reasons and deterministic facts, never the model's
draft (which may be the product of a prompt injection).
"""

from __future__ import annotations

from ..guardrails.grounding import describe_ungrounded
from ..guardrails.note_text import DRAFT_HEADING, clean_note_text
from ..guardrails.sla_math import sla_note_lines
from ..policy.engine import TICKET_UNREADABLE
from ..ticket_rules import NOTE_HEADER
from .context import RunContext

HEADER = NOTE_HEADER


def _facts_lines(ctx: RunContext) -> list[str]:
    sla = ctx.sla
    if sla is None:
        return []
    lines = sla_note_lines(sla)
    if sla.missing_fields:
        lines.append("Please ask in one message for: " + ", ".join(sla.missing_fields))
    return lines


def _left_out_lines(ctx: RunContext) -> list[str]:
    """The rules read the whole ticket; only the model did not."""
    omitted = ctx.bundle.older_entries_omitted if ctx.bundle else 0
    if not (omitted and ctx.llm_calls):
        return []
    return [f"Not shown to the AI: {omitted} older messages or notes. Check them as well."]


def _dedup_lines(ctx: RunContext) -> list[str]:
    d = ctx.dedup
    if d is None:
        return []
    lines = []
    if d.probable_duplicate_of:
        lines.append(f"Probable duplicate of ticket {d.probable_duplicate_of} (not closed).")
    if d.cluster_id:
        lines.append(f"Incident cluster {d.cluster_id}: consider a parent incident.")
    return lines


def _knowledge_lines(ctx: RunContext) -> list[str]:
    found = [f"Knowledge: {hit.kb_id} — {clean_note_text(hit.title)}" for hit in ctx.kb_hits]
    if ctx.kb_search_failed:  # what an earlier search found is still true
        return [*found, f"Knowledge: {SEARCH_FAILED}"]
    if ctx.kb_readable is not None and not found:
        return [f"Knowledge: nothing found. {searched_line(ctx.kb_readable)}"]
    return found


#: Never "nothing found": that would say that no article exists.
SEARCH_FAILED = (
    "the search in the articles failed. Nobody knows yet whether there is an article for this "
    "question. Search in the helpdesk, and tell the technical owner."
)


def searched_line(readable: int) -> str:
    """Without it a broken import of the articles looks like a question nobody wrote about."""
    if not readable:
        return "There is no article that this search may read: check the import of the articles."
    return f"Articles that this search may read: {readable}."


def _proposal_lines(ctx: RunContext) -> list[str]:
    lines = []
    if ctx.draft is not None:
        draft = clean_note_text(ctx.draft.text)
        lines.append(f"{DRAFT_HEADING}\n{draft}")
    if ctx.handoff is not None:
        card = clean_note_text(ctx.handoff.render())
        lines.append("Handoff card for L2:\n" + card)
    return lines


def render_note(ctx: RunContext) -> str:
    decision = ctx.decision
    assert decision is not None
    lines = [
        HEADER,
        f"Action: {decision.action} · Risk: {decision.risk_level}",
        "Reasons: " + ", ".join(decision.reasons),
    ]
    if ctx.topic:
        lines.append(f"Topic: {ctx.topic}")
    flags = ctx.flags()
    if flags:
        lines.append("Flags: " + ", ".join(flags))
    if ctx.grounding is not None and not ctx.grounding.passed:
        found = describe_ungrounded(ctx.grounding.ungrounded_entities)
        lines.append(f"Ungrounded entities: {found}; values withheld, see the audit hashes")
    if TICKET_UNREADABLE in decision.reasons:
        lines.append(f"The ticket could not be processed (error code {ctx.error_code}).")
    lines += _left_out_lines(ctx) + _facts_lines(ctx) + _dedup_lines(ctx) + _knowledge_lines(ctx)
    if decision.action == "AUTO_INTERNAL_NOTE":
        lines += _proposal_lines(ctx)
    else:
        lines.append("No reply was sent and no status was changed. A human decision is needed.")
    return "\n".join(lines)
