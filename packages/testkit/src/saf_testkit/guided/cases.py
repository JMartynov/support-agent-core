"""A made-up case of an automatic run: stored, told by a note in the ticket, taken and closed."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
from pathlib import Path
from typing import Any

from saf_core.config import load_config
from saf_core.human_cases import Case, CaseStore, StoredHumanQueue, load_human_cases_config
from saf_core.human_cases.cli import main
from saf_core.reliability import HumanReviewRequest, StepKey
from saf_core.replies.cli import Console, identity

from .desk import Desk, Ticket
from .store import APPROVER, asked

REASON = "MADE_UP_FOR_THE_DEMO"


def settings(state: Path) -> dict[str, Any]:
    """The section ``human_cases`` of a demo."""
    database = (state / "cases.sqlite").as_posix()
    return {"enabled": True, "tell_by": "ticket_note", "database": database}


def _store(state: Path) -> CaseStore:
    config = load_config(state / "saf.yaml")
    return CaseStore(load_human_cases_config(config).database, identity(config)[0].tenant_id)


def _request(store: CaseStore, ticket: Ticket) -> HumanReviewRequest:
    key = hashlib.sha256(f"demo\n{ticket.id}".encode()).hexdigest()
    return HumanReviewRequest(StepKey(store.tenant_id, key, 0), "demo", REASON, ticket.id)


def _open(store: CaseStore, ticket: Ticket) -> Case | None:
    mine = (case for case in store.open_cases() if case.reason == REASON.lower())
    return next((case for case in mine if case.ticket_id == ticket.id), None)


def arise(desk: Desk, ticket: Ticket) -> Case | None:
    """A run asks for a person, then the scheduler's command runs. ``None``: it did not work."""
    store = _store(desk.state)
    asyncio.run(StoredHumanQueue(store).queue_for_human_approval(_request(store, ticket)))
    update(desk)
    return _open(store, ticket)


def update(desk: Desk) -> dict[str, Any]:
    """The answer of ``saf-cli case update``."""
    written: list[str] = []
    config = ["--config", str(desk.state / "saf.yaml")]
    with contextlib.redirect_stderr(io.StringIO()), desk.approving():
        main(["case", "update", *config], Console(write=written.append))
    found: dict[str, Any] = json.loads(written[0]) if written else {}
    return found


def settle_as_person(desk: Desk, case: Case) -> str:
    """The core's own commands, which need a terminal. Empty: closed, otherwise why not."""
    which = ["--config", str(desk.state / "saf.yaml"), "--case", case.case_id, "--by", APPROVER]
    if case.taken_by is None and (refused := asked(["case", "take", *which], main)):
        return refused
    return asked(["case", "close", *which], main)


def settled_by_the_run(desk: Desk, ticket: Ticket) -> bool:
    """Acceptance test: no script stands in for the person, so the run withdraws its question."""
    store = _store(desk.state)
    asyncio.run(StoredHumanQueue(store).withdraw_human_review(_request(store, ticket)))
    return _open(store, ticket) is None
