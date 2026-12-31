"""What a text of the client may rest on, and what is left when it does not."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from saf_core.guardrails.grounding import extract_entities, ungrounded, verify
from saf_core.models import DraftReplyProposal, HandoffCard

from .service import clean_text

if TYPE_CHECKING:
    from .tools_write import WriteRun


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
    return list(dict.fromkeys(missing))
