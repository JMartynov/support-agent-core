"""The hand-over note.

The engineer who opens the ticket in the helpdesk sees what the investigation found: the summary,
without the sentences that name something the tools never returned. The draft reply stays out
unless ``mcp.handover_draft`` is on, or the unknown topic is all that stops the reply: a person has
to send it then. It is marked as not approved and written only when all of it passes the checks.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field
from saf_core.guardrails.grounding import (
    describe_ungrounded,
    extract_entities,
    ungrounded,
    unsourced,
)
from saf_core.guardrails.prompt_boundary import detect_prompt_injection

_SENTENCE_END = re.compile(r"(?<=[.!?])\s++|\n++")
SUMMARY_WITHHELD = "summary_withheld_ungrounded"
SUMMARY_PART_WITHHELD = "summary_part_withheld_ungrounded"
CITATION_UNGROUNDED = "citation_ungrounded"
DRAFT_HEADER = "UNAPPROVED draft reply (not sent; a person must check and send it):"
DRAFT_IN_CHAT = "A draft reply was prepared; it is only in the agent's chat."
DRAFT_FAILED = "A draft reply was prepared but did not pass the checks; it is not shown."


class HitlDraft(BaseModel):
    """``content`` of a hand-over."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    summary: str = Field(default="", max_length=500)
    draft_reply: str | None = Field(default=None, max_length=2000)
    cited_kb_ids: list[str] = Field(default_factory=list, max_length=10)


@dataclass(frozen=True)
class GroundedText:
    text: str
    withheld: tuple[str, ...]  # hard entities of the sentences that were left out
    sentences: int = 0  # how many were left out

    def reasons(self, citation_ungrounded: bool) -> list[str]:
        found = []
        if self.withheld:
            found.append(SUMMARY_PART_WITHHELD if self.text else SUMMARY_WITHHELD)
        return [*found, CITATION_UNGROUNDED] if citation_ungrounded else found

    def lines(self, clean: Callable[[str], str]) -> list[str]:
        """The note lines; ``clean`` masks personal data and secrets."""
        lines = ["Summary: " + " ".join(clean(self.text).split())] if self.text else []
        return [*lines, withheld_line(self)] if self.withheld else lines


def grounded_part(text: str, evidence: str) -> GroundedText:
    """The sentences without an entity the evidence does not have."""
    missing = ungrounded(extract_entities(text), evidence)
    if not missing:
        return GroundedText(text, ())
    sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
    kept = [s for s in sentences if not ungrounded(extract_entities(s), evidence)]
    part = " ".join(kept)
    if ungrounded(extract_entities(part), evidence):  # joined sentences must pass as well
        part, kept = "", []
    return GroundedText(part, tuple(missing), len(sentences) - len(kept))


def withheld_line(part: GroundedText) -> str:
    """Kinds and counts only: the values come from the model and may be chosen by an attacker."""
    return (
        f"Withheld from the summary: {part.sentences} sentence(s) with details that are not in the "
        f"ticket or the knowledge base: {describe_ungrounded(part.withheld)}."
    )


def draft_passes(draft: HitlDraft, evidence: str, sources: str, ticket_injection: bool) -> bool:
    """A draft is shown whole or not at all, and never for a ticket with hidden instructions.
    ``sources``: see ``unsourced``."""
    text = draft.draft_reply or ""
    if ticket_injection or detect_prompt_injection(text):
        return False
    missing = ungrounded([*extract_entities(text), *draft.cited_kb_ids], evidence)
    return not missing and not unsourced(text, draft.cited_kb_ids, sources)
