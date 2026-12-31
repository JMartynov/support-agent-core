"""``write_note``, kind ``article``: a colleague's correction becomes a draft article.

Two calls. The first one stores nothing: it returns title, text and scope as they would be stored,
for the engineer to read, and a code for exactly this content. The second one with the code stores
the draft. The server cannot see whether the engineer really said yes. So a draft is all that can
come out of it: internal, not found by the search, and active only after a person has approved it
with a passphrase in another window (``saf_core.knowledge.approval_cli``).

Nothing is written to the ticket.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import Field, ValidationError
from saf_adapter_sdk import storable
from saf_core.knowledge.article_drafts import (
    Article,
    ArticleDrafts,
    ArticleDraftsConfig,
    ArticleRefusedError,
    DraftSource,
)
from saf_core.knowledge.article_text import unseen, with_line_breaks

from . import other_tickets
from .evidence import session_evidence
from .models import ArticleDraft, WriteOutcome
from .proposal_help import schema_errors
from .service import McpBackend, TicketView, sha256
from .tools_read import json_tokens
from .tools_write import Strict, WriteCall, WriteRun, guarded, open_for_write

ACTION = "propose_article"
SUFFIX = ".article"
KIND_TEXT = "the engineer's correction as a draft article; only when they ask for it."
#: Short, because every client loads it. The answer to the first call says the rest.
CONTENT_TEXT = (
    'article: {"title", "text": in your own words, not the customer\'s; "scope", "confirm": only '
    "if next_step asks for it}"
)
#: [proposed] So many words in a row are taken over, not a usual phrase.
CUSTOMER_RUN = 8
#: Of the text, so that the answer stays below the limit of every tool result.
MAX_TOKENS = 1200

NOT_SAVED = "Nothing was stored. "
CONFIRM_STEP = NOT_SAVED + (
    "Show the engineer title, text, scope and language exactly as in article. Only if they "
    "confirm them, call again with the same content and confirm {code}. If they change anything, "
    "send the new content without confirm."
)
STORED_STEP = (
    "Stored as a draft. The search does not find it, and you cannot approve it. Tell the engineer: "
    "an approver reads it in their own terminal and looks for names of people and companies, which "
    "are not removed automatically: saf-cli kb approve --id {id} --approver <staff id> --reviewer "
    "<role> --effective-from {day}T00:00:00Z --config <saf.yaml>. It stays internal unless they "
    "add --public."
)
APPROVED_STEP = (
    "Nothing new was stored: this correction is already an approved article ({id}). Tell the "
    "engineer. It needs no other approval."
)
SCOPE_STEP = NOT_SAVED + "Ask the engineer who may see the article. Possible for scope: {scopes}."
NO_SCOPE_STEP = NOT_SAVED + (
    "Neither the ticket nor this server has a scope, so it is not known who may see the article. "
    "The administrator sets mcp.acl_scopes."
)
STEPS: Mapping[str, str] = {
    "hidden_instructions_in_ticket": "A person must read this ticket in the helpdesk first.",
    "ticket_not_readable": "The ticket could not be read, so the text cannot be checked.",
    "customer_not_known": "The ticket names no customer, so an erasure request could not find the "
    "article. Write it by hand in the helpdesk.",
    "hidden_characters": "Title or text holds characters that nobody sees: {named}. Send it again "
    "without them; an emoji can bring one along.",
    "scope_not_usable": "The scope of the ticket cannot be the scope of an article: only letters, "
    "digits and _ . : - without spaces. The administrator must change its name.",
    "not_an_article": "Title or text is empty, too long or holds an instruction to an AI.",
    "article_too_long": "Shorten the text, or make two articles of it.",
    "text_of_the_customer": "It repeats words of the customer. Say it in your own words, and of an "
    "error message give only the code or the first words.",
    "text_of_a_file": "It repeats a file of the ticket. Say it in your own words, and of an error "
    "message give only the code or the first words.",
    other_tickets.LABEL: "It repeats another ticket that you saw. Leave that out.",
    other_tickets.LABEL_FULL: "This server has shown so many tickets that it can no longer check "
    "for text of other tickets. Do not try again: tell the engineer to restart the server and "
    "start a new chat.",
}


class ArticleContent(Strict):
    """``content`` of the kind ``article``."""

    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=4000)
    scope: str | None = Field(default=None, max_length=64)
    language: str = Field(default="en", pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
    confirm: str | None = Field(default=None, max_length=64)


def enable(backend: McpBackend, config: ArticleDraftsConfig) -> None:
    if config.enabled:
        backend.article_drafts = ArticleDrafts(backend.db, clock=lambda: backend.now())


async def propose(call: WriteCall, content: Mapping[str, Any]) -> WriteOutcome:
    run, early = await open_for_write(call)
    if early is not None:
        return early
    return await guarded(run, _propose(run, storable(content)))


async def _propose(run: WriteRun, raw: Mapping[str, Any]) -> WriteOutcome:
    try:
        content = ArticleContent.model_validate(dict(raw))
    except ValidationError as exc:
        return run.finish("REJECTED", reasons=["invalid_article"], **schema_errors(exc))
    problem = _unusable(run.view)
    if problem is not None:
        return _refused(run, problem)
    scopes = _scopes(run)
    scope = content.scope or (scopes[0] if len(scopes) == 1 else None)
    if scope not in scopes:
        return _ask_for_scope(run, scopes, "scope_needed" if scope is None else "scope_not_allowed")
    assert scope is not None and run.backend.article_drafts is not None
    try:
        article = run.backend.article_drafts.checked(
            content.title, content.text, scope, content.language
        )
    except ArticleRefusedError as exc:
        reason = exc.reason if exc.reason in STEPS else "not_an_article"
        return _refused(run, reason, named=unseen(with_line_breaks(content.title + content.text)))
    problem = await _foreign_text(run, article)
    if problem is not None:
        return _refused(run, problem)
    return await _confirmed(run, article, content.confirm)


def _refused(run: WriteRun, reason: str, named: str = "") -> WriteOutcome:
    step = NOT_SAVED + STEPS[reason].format(named=named)
    return run.finish("REJECTED", reasons=[reason], next_step=step)


def _unusable(view: TicketView) -> str | None:
    if view.unreadable:
        return "ticket_not_readable"
    if view.prompt_injection:
        return "hidden_instructions_in_ticket"
    return None if view.bundle.requester_ref else "customer_not_known"


def _scopes(run: WriteRun) -> tuple[str, ...]:
    """Scopes are labels without an order, so every other one could be wider than the ticket's. A
    ticket without a scope is visible to everybody: then one of the engineer's own."""
    own = run.view.bundle.acl_scope
    return run.backend.auth.acl_scopes if own is None else (own,)


def _ask_for_scope(run: WriteRun, scopes: tuple[str, ...], reason: str) -> WriteOutcome:
    step = SCOPE_STEP.format(scopes=", ".join(scopes)) if scopes else NO_SCOPE_STEP
    return run.finish("REJECTED", reasons=[reason], next_step=step)


async def _foreign_text(run: WriteRun, article: Article) -> str | None:
    text, view = f"{article.title}\n{article.body}", run.view
    if json_tokens(text) > MAX_TOKENS:
        return "article_too_long"
    customer = [view.client_text, view.quoted_text, *(value for _, value in view.form_fields)]
    if any(other_tickets.shares_words(text, said, CUSTOMER_RUN) for said in customer):
        return "text_of_the_customer"
    others = run.backend.other_tickets
    if other_tickets.shares_words(text, others.extracts(run.ticket_id), CUSTOMER_RUN):
        return "text_of_a_file"
    if others.full:
        return other_tickets.LABEL_FULL
    evidence = await session_evidence(run)
    copied = others.is_copied(text, run.ticket_id, evidence, view.client_text)
    return other_tickets.LABEL if copied else None


def _code(run: WriteRun, article: Article) -> str:
    parts = [run.ticket_id, article.title, article.body, article.acl_scope, article.language]
    return sha256(json.dumps(parts))[:12]


async def _confirmed(run: WriteRun, article: Article, confirm: str | None) -> WriteOutcome:
    code = _code(run, article)
    run.content_hash = code
    shown = ArticleDraft(title=article.title, scope=article.acl_scope, language=article.language)
    if confirm != code:
        return run.finish(
            "DRY_RUN",
            reasons=["not_saved_confirm_first"],
            article=shown.model_copy(update={"text": article.body, "confirm": code}),
            next_step=CONFIRM_STEP.format(code=code),
        )
    drafts, bundle, tenant = run.backend.article_drafts, run.view.bundle, run.backend.auth.tenant_id
    assert drafts is not None and bundle.requester_ref is not None
    source = DraftSource(tenant, run.ticket_id, bundle.requester_ref, run.run_id)
    async with run.backend.marker_lock(f"article:{run.ticket_id}"):
        draft, existed = drafts.store(source, article)
    waits = draft.status == "draft"
    step = STORED_STEP if waits else APPROVED_STEP
    return run.finish(
        "WRITTEN",
        reasons=["stored_as_draft" if waits else "already_approved", draft.chunk_id],
        already_existed=existed,
        article=shown.model_copy(
            update={"draft_id": draft.chunk_id, "visibility": draft.visibility}
        ),
        next_step=step.format(id=draft.chunk_id, day=run.backend.now().date()),
    )
