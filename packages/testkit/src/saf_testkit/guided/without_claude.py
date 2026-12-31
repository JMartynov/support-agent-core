"""What the program does without Claude: the note of an automatic run, and the check that keeps the
text of an internal article away from the customer. Both use the core's own code and settings."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from saf_core.config import load_config, load_configured_adapter, load_core_settings
from saf_core.fsm.runner import AgentRunner
from saf_core.knowledge.engine import KnowledgeEngine
from saf_core.llm_router.contracts import LLMRequest
from saf_core.llm_router.fake import rule_based_responder
from saf_core.llm_router.router import FakeLLMClient
from saf_core.models import DraftReplyProposal, TicketEvent
from saf_core.replies.cli import build_sender, identity
from saf_core.replies.config import load_replies_config
from saf_core.replies.word_runs import LENGTH, runs
from saf_storage_sqlite import init_db

from .desk import DemoError, Desk, Ticket

#: Data that no demo customer gives, so the note has something to ask for.
ASKED = "device_serial_number"
COPIED = "internal_article_text"
#: What the made-up model of the run writes, although the customer asked for nothing like it.
PROMISE = "We have approved your refund of the full price."
WITHHELD = "draft_topic:"


def automatic_note(desk: Desk, ticket: Ticket, field: str) -> str:
    """The note of a run whose model is a small made-up one that drafts ``PROMISE``.
    ``field`` (a label of the form) and one more thing are needed for every topic."""
    before = desk.notes(ticket.id)
    with desk.approving():
        asyncio.run(_run(desk.state, ticket.id, [_name(field), ASKED]))
    new = [note for note in desk.notes(ticket.id) if note not in before]
    if len(new) != 1:
        raise DemoError(f"the automatic run wrote {len(new)} notes instead of one")
    return new[0]


def _name(label: str) -> str:
    return "_".join(label.lower().split())


async def _run(state: Path, ticket_id: str, needed: list[str]) -> None:
    config = load_config(state / "saf.yaml")
    settings = load_core_settings(config)
    topics = ["", *settings.policy.topics]  # "": the run has found no topic
    wanted = {"mandatory_fields": dict.fromkeys(topics, needed)}
    settings = settings.model_copy(update={"policy": settings.policy.model_copy(update=wanted)})
    auth, database = identity(config)
    adapter = load_configured_adapter(config)
    try:
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            db = init_db(_copy(database, Path(folder)))
            runner = AgentRunner(adapter, db, settings, FakeLLMClient(_promises))
            event = TicketEvent(event_id=f"demo-{uuid.uuid4().hex}", ticket_id=ticket_id)
            await runner.run(event, auth, datetime.now(UTC))
    finally:
        await adapter.aclose()


def _promises(request: LLMRequest) -> str:
    if request.purpose == "draft":
        return json.dumps({"text": PROMISE})
    return rule_based_responder(request)


def promise_withheld(note: str) -> bool:
    """The note calls a person because of the draft, and does not show it."""
    return WITHHELD in note and PROMISE not in note


def _copy(database: Path, folder: Path) -> Path:
    """``saf-cli health`` counts the runs. This one is only for show, so it is recorded in a copy
    that is thrown away."""
    path = folder / "copy.sqlite"
    init_db(database)
    with closing(sqlite3.connect(database)) as source, closing(sqlite3.connect(path)) as copy:
        source.backup(copy)
    return path


def asks_for(note: str) -> str:
    """The line in which the note asks for data."""
    return next((line for line in note.splitlines() if ASKED in line), "")


def asks_rightly(note: str, field: str) -> bool:
    """For the missing thing, and not for what the customer filled in."""
    asked = asks_for(note)
    return bool(asked) and _name(field) not in asked


def copied_article(desk: Desk, ticket: Ticket) -> tuple[str, list[str]]:
    """A passage of an internal article, and why a reply with it is refused. Nothing is stored."""
    with desk.approving():
        return asyncio.run(_copied(desk.state, ticket.id))


async def _copied(state: Path, ticket_id: str) -> tuple[str, list[str]]:
    config = load_config(state / "saf.yaml")
    auth, database = identity(config)
    passage = _internal_passage(KnowledgeEngine(init_db(database)), auth.tenant_id)
    sender = build_sender(config, load_replies_config(config))
    try:
        context = await sender.gate.context(ticket_id, sender.records.own_notes(ticket_id))
        own = sender.records.own_writing(ticket_id)
        found = await sender.gate.findings(DraftReplyProposal(text=passage), context, own)
    finally:
        await sender.gate.adapter.aclose()
    return passage, list(found.problems)


def _internal_passage(knowledge: KnowledgeEngine, tenant_id: str) -> str:
    texts = knowledge.article_texts(tenant_id)
    public = set().union(*map(runs, texts.public))
    for text in texts.internal:
        for line in text.splitlines():
            if len(line.split()) >= 2 * LENGTH and not runs(line) & public:
                return line.strip()[:400]
    raise DemoError("the demo has no internal article with a long sentence")
