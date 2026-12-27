"""The prepared replies, read from the store of the MCP server, and their approval."""

from __future__ import annotations

import contextlib
import io
import json
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from saf_core.reliability.health import read_only_address
from saf_core.replies import cli

from .desk import Desk

STORE = "replies.sqlite"
APPROVERS = "approvers.json"
APPROVER = "demo-engineer"
WAITING, SENT = "PREPARED", "SENT"
Command = Callable[[Sequence[str], cli.Console], int]


@dataclass(frozen=True)
class Draft:
    reply_id: str
    ticket_id: str
    state: str
    text: str


def drafts(state: Path, ticket_id: str | None = None) -> list[Draft]:
    """Oldest first. The store forgets a text once it is sent."""
    path = state / STORE
    if not path.exists():
        return []
    with closing(sqlite3.connect(read_only_address(path), uri=True)) as store:
        rows = store.execute(
            "SELECT reply_id, ticket_id, state, text FROM reply_drafts ORDER BY created_at, rowid"
        ).fetchall()
    found = [Draft(str(r), str(t), str(s), str(text or "")) for r, t, s, text in rows]
    return [d for d in found if ticket_id in (None, d.ticket_id)]


def waiting(state: Path, ticket_id: str | None = None) -> list[Draft]:
    return [d for d in drafts(state, ticket_id) if d.state == WAITING]


def approve_as_person(desk: Desk, draft: Draft) -> str:
    """The core's own approval: it shows the text and asks for the passphrase. Empty: sent,
    otherwise why not."""
    who = ["--approver", APPROVER, "--config", str(desk.state / "saf.yaml")]
    if refused := registered(desk):
        return refused
    with desk.approving():
        refused = asked(["reply", "approve", "--reply-id", draft.reply_id, *who])
    return "" if state_of(desk.state, draft.reply_id) == SENT else refused or "not sent"


def registered(desk: Desk) -> str:
    """The person's passphrase, asked for once. Empty: it is there, otherwise why not."""
    if (desk.state / APPROVERS).exists():
        return ""
    print("First approval: choose a passphrase of at least 12 characters.")
    print("Not a real password: it is only for this demo and deleted with it.")
    who = ["--approver", APPROVER, "--config", str(desk.state / "saf.yaml")]
    return asked(["reply", "register", *who])


def asked(command: list[str], main: Command = cli.main) -> str:
    """Runs a command that talks to the person; its answer for programs is not shown."""
    results: list[str] = []
    errors = io.StringIO()

    def show(text: str) -> None:
        if text.lstrip().startswith("{"):
            results.append(text)
        else:
            print(text)

    with contextlib.redirect_stderr(errors):
        code = main(command, cli.Console(write=show))
    return "" if code == 0 else reason_in(errors.getvalue(), "".join(results))


def reject(desk: Desk, draft: Draft, reason: str) -> bool:
    """``True``: the reply is withdrawn and can no longer be sent."""
    config = ["--config", str(desk.state / "saf.yaml")]
    with contextlib.redirect_stderr(io.StringIO()), desk.approving():
        cli.main(
            ["reply", "reject", *config, "--reply-id", draft.reply_id, "--reason", reason],
            cli.Console(write=lambda _: None),
        )
    return state_of(desk.state, draft.reply_id) not in (WAITING, SENT)


def approve_as_script(desk: Desk, draft: Draft) -> str:
    """Acceptance test only; empty: sent, otherwise why not. The core lets the script approve only
    for test recipients, and a passage that needs a person only where a setting allows that."""
    written: list[str] = []
    errors = io.StringIO()
    config = ["--config", str(desk.state / "saf.yaml")]
    with contextlib.redirect_stderr(errors), desk.approving():
        cli.main(
            ["reply", "test-approve", *config, "--reply-id", draft.reply_id],
            cli.Console(write=written.append),
        )
    if state_of(desk.state, draft.reply_id) == SENT:
        return ""
    return reason_in(errors.getvalue(), "".join(written))


def confirmed_by_script(state: Path, reply_id: str) -> list[str]:
    """Labels of the doubtful passages in the script's approval that sent this reply."""
    with closing(sqlite3.connect(read_only_address(state / STORE), uri=True)) as db:
        rows = db.execute(
            "SELECT a.confirmed FROM reply_approvals a JOIN reply_drafts d "
            "ON a.approval_id = d.approval_id WHERE d.reply_id = ? AND a.scripted = 1",
            (reply_id,),
        ).fetchall()
    return list(dict.fromkeys(str(found[0]) for row in rows for found in json.loads(row[0])))


def reason_in(*answers: str) -> str:
    """The core names its reasons as short labels, never with text of the ticket."""
    for said in (found for answer in answers for found in _objects(answer)):
        labels = said.get("refused") or [said.get("error") or said.get("reason")]
        if any(labels):
            return " ".join(str(label) for label in labels)
    return "not sent"


def _objects(answer: str) -> list[dict[str, Any]]:
    """The JSON objects in an output that may also hold warnings of a library."""
    found = []
    for line in (answer, *answer.splitlines()):
        with contextlib.suppress(ValueError):
            data = json.loads(line)
            if isinstance(data, dict):
                found.append(data)
    return found


def state_of(state: Path, reply_id: str) -> str:
    return next((d.state for d in drafts(state) if d.reply_id == reply_id), "")
