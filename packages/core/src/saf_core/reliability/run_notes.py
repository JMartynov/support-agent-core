"""Notes of automatic runs with an open outcome (issue #241): list them, and record what a person
saw in the ticket.

``saf-cli note open`` shows them. ``saf-cli note settle --found`` or ``--missing`` closes one after
a person looked at the ticket. Nothing is read from the helpdesk or sent to it. After ``--found``
the message counts as answered. After ``--missing`` the next event for the same message looks for
the note once more and then writes it.

A crashed run leaves a step that nobody goes on with, so PENDING and RECONCILING count too as soon
as their time is over.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from saf_storage_sqlite import Database

from ..replies.cli import Console
from ..replies.models import ReplyRefused
from .audit_trail import AuditTrailWriter
from .ledger import ExecutionLedger, LedgerEntry, LedgerStatus

DECISION_TYPE = "note_settled"
#: A note that is still on its way must not be declared missing.
MIN_AGE = timedelta(minutes=5)
MOST_TICKETS = 10
_TICKET_ID = re.compile(r"[A-Za-z0-9_.:-]{1,64}")
_TYPED = 6  # characters of the marker
#: The marker of an automatic run comes from its own step (``fsm.ledger_write``); that of a chat
#: note, a reply or a ticket change does not.
_OPEN = """
SELECT * FROM execution_ledger
WHERE tenant_id = :tenant AND correlation_id = 'saf-' || substr(idempotency_key, 1, 24)
  AND (status = 'AMBIGUOUS'
       OR (status = 'RECONCILING' AND COALESCE(reconcile_deadline_at, '') < :now)
       OR (status = 'PENDING' AND COALESCE(lease_expires_at, '') < :now))
ORDER BY created_at
"""
_TICKET = """
SELECT DISTINCT json_extract(decision_json, '$.ticket_id') FROM audit_trail_decisions
WHERE tenant_id = :tenant AND json_extract(decision_json, '$.idempotency_key') = :key
"""
#: A run that crashed has no audit record: the tickets of the runs that were going on at that time.
_MAYBE = """
SELECT DISTINCT ticket_id FROM workflow_runs
WHERE tenant_id = :tenant AND trigger_event_id NOT LIKE 'mcp:%' AND started_at <= :written
  AND (finished_at IS NULL OR finished_at >= :written)
ORDER BY started_at DESC
"""


@dataclass(frozen=True)
class OpenRunNote:
    entry: LedgerEntry
    ticket_id: str | None
    possible_tickets: tuple[str, ...]
    written: datetime
    updated_at: str

    @property
    def marker(self) -> str:
        return self.entry.correlation_id

    def shown(self) -> dict[str, object]:
        known: dict[str, object] = {"ticket_id": self.ticket_id}
        if self.ticket_id is None:
            known["possible_tickets"] = list(self.possible_tickets[:MOST_TICKETS])
        started = self.written.isoformat(timespec="seconds")
        return {"marker": self.marker, **known, "state": self.entry.status, "started_at": started}


def add_parsers(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    listing = commands.add_parser("open", help="notes of automatic runs with an open outcome")
    text = "record what you saw in the ticket (interactive); sends nothing"
    settle = commands.add_parser("settle", help=text)
    settle.add_argument("--marker", required=True, help="marker of the note, from 'note open'")
    saw = settle.add_mutually_exclusive_group(required=True)
    saw.add_argument("--found", action="store_true", help="the note is in the ticket")
    saw.add_argument("--missing", action="store_true", help="the note is not in the ticket")
    settle.add_argument("--ticket", help="ticket of the note, if 'note open' does not know it")
    settle.add_argument("--by", required=True, help="opaque staff id, no name")
    for command in (listing, settle):
        command.add_argument("--tenant", required=True, help="tenant id")
        command.add_argument("--db", required=True, type=Path, help="database of the runs")


def _now() -> datetime:
    return datetime.now(UTC)


def open_notes(db: Database, tenant: str) -> list[OpenRunNote]:
    now = _now().isoformat(timespec="microseconds")
    with closing(db.connect("ledger")) as conn:
        found = []
        for row in conn.execute(_OPEN, {"tenant": tenant, "now": now}).fetchall():
            entry = LedgerEntry.from_row(row)
            of_step = {"tenant": tenant, "key": entry.key.idempotency_key}
            tickets = [str(r[0]) for r in conn.execute(_TICKET, of_step) if r[0]]
            at_that_time = {"tenant": tenant, "written": row["created_at"]}
            maybe = [] if tickets else [str(r[0]) for r in conn.execute(_MAYBE, at_that_time)]
            ticket = tickets[0] if tickets else None
            written = datetime.fromisoformat(str(row["created_at"]))
            found.append(OpenRunNote(entry, ticket, tuple(maybe), written, str(row["updated_at"])))
    return found


def show_open(args: argparse.Namespace, console: Console) -> int:
    notes = open_notes(Database(args.db), args.tenant)
    console.write(json.dumps([note.shown() for note in notes], indent=2))
    return 0


def _chosen(notes: Sequence[OpenRunNote], marker: str) -> OpenRunNote:
    found = [note for note in notes if note.marker == marker]
    if not found:
        raise ReplyRefused("no_note_to_settle")
    if _now() - datetime.fromisoformat(found[0].updated_at) < MIN_AGE:
        raise ReplyRefused("note_is_younger_than_5_minutes")
    return found[0]


def _ticket(note: OpenRunNote, given: str | None) -> str:
    """After a crash only the person knows the ticket, and the audit record needs it."""
    if given is None:
        if note.ticket_id is None:
            raise ReplyRefused("ticket_is_not_known_use_--ticket")
        return note.ticket_id
    known = (note.ticket_id,) if note.ticket_id else note.possible_tickets
    fits = given in known if known else _TICKET_ID.fullmatch(given)
    if not fits:
        raise ReplyRefused("not_a_ticket_of_this_note")
    return given


def _confirm(console: Console, note: OpenRunNote, ticket: str, found: bool) -> None:
    console.write(
        f"Look for the marker {note.marker} in the notes of ticket {ticket} in the helpdesk now."
    )
    console.write(
        "You record: the note is there. The agent writes no other note for this customer message."
        if found
        else "You record: the note is missing. The agent may write it at the next event for this "
        "customer message. If it is there after all, the ticket may get it twice."
    )
    try:
        prompt = f"Type the last {_TYPED} characters of the marker to record this: "
        answer = console.ask(prompt).strip()
    except EOFError:
        answer = ""
    if answer != note.marker[-_TYPED:]:
        raise ReplyRefused("not_confirmed")


def settle(args: argparse.Namespace, console: Console) -> int:
    """One audit record before the change, so that none is without a trace, and one after it."""
    db = Database(args.db)
    note = _chosen(open_notes(db, args.tenant), args.marker)
    ticket = _ticket(note, args.ticket)
    _confirm(console, note, ticket, args.found)
    saw = "note_found" if args.found else "note_missing"
    audit, key = AuditTrailWriter(db), note.entry.key
    ids = {"correlation_id": note.marker, "idempotency_key": key.idempotency_key}
    record = {"ticket_id": ticket, **ids, "approved_by": args.by}
    said = {"action": saw, "ledger_status": str(note.entry.status)}
    audit.append(args.tenant, DECISION_TYPE, {**record, **said})
    to = LedgerStatus.SUCCEEDED if args.found else LedgerStatus.FAILED
    entry, changed = ExecutionLedger(db).settle_unchanged(note.entry, to, note.updated_at)
    result = {"action": f"{saw}_{'recorded' if changed else 'not_recorded'}"}
    audit.append(
        args.tenant, DECISION_TYPE, {**record, **result, "ledger_status": str(entry.status)}
    )
    console.write(json.dumps({"ok": changed, "marker": note.marker, "state": entry.status}))
    return 0 if changed else 1
