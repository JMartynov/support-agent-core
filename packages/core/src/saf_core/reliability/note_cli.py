"""``saf-cli note absent``: a person records that a note from the chat never arrived (issue #67).

While the outcome of a note is unknown, no other chat note is written on that ticket. A person looks
at the ticket; if the note is not there, this command closes the step as FAILED. Nothing is sent. A
later call with the same text looks for the note again before it writes.

``note open`` and ``note settle`` do the same for the notes of automatic runs (``.run_notes``).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from saf_storage_sqlite import Database

from ..replies.approvers import _APPROVER_ID
from ..replies.cli import Console
from ..replies.models import ReplyRefused
from . import run_notes
from .audit_trail import AuditTrailWriter
from .ledger import ExecutionLedger, LedgerStatus, StepKey
from .run_notes import DECISION_TYPE, MIN_AGE

#: ``saf_mcp_server.engineer_notes.TOOL_NAME``. Replies have their own command.
TOOL = "save_engineer_note"
_OPEN_NOTES = """
SELECT l.idempotency_key, l.step_index, l.correlation_id, l.created_at, l.updated_at
FROM execution_ledger l JOIN workflow_runs r
  ON r.tenant_id = l.tenant_id AND r.trigger_event_id = ? || l.correlation_id
WHERE l.tenant_id = ? AND r.ticket_id = ? AND l.status = 'AMBIGUOUS'
ORDER BY l.created_at
"""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="saf-cli note", description="notes with an open outcome")
    commands = parser.add_subparsers(dest="command", required=True)
    text = "record that a note is not in the ticket (interactive); sends nothing"
    absent = commands.add_parser("absent", help=text)
    absent.add_argument("--tenant", required=True, help="tenant id")
    absent.add_argument("--ticket", required=True, help="ticket id in the helpdesk")
    absent.add_argument("--by", required=True, help="opaque staff id, no name")
    absent.add_argument("--db", required=True, type=Path, help="database of the MCP server")
    run_notes.add_parsers(commands)
    return parser


@dataclass(frozen=True)
class OpenNote:
    key: StepKey
    marker: str
    written: datetime
    last_tried: datetime


def _open_note(tenant: str, row: sqlite3.Row) -> OpenNote:
    key = StepKey(tenant, str(row["idempotency_key"]), int(row["step_index"]))
    times = (datetime.fromisoformat(str(row[name])) for name in ("created_at", "updated_at"))
    return OpenNote(key, str(row["correlation_id"]), *times)


def _open_notes(db: Database, tenant: str, ticket: str) -> list[OpenNote]:
    conn = db.connect("ledger")
    try:
        rows: list[sqlite3.Row] = conn.execute(
            _OPEN_NOTES, (f"mcp:{TOOL}:", tenant, ticket)
        ).fetchall()
    finally:
        conn.close()
    return [_open_note(tenant, row) for row in rows]


def _checked(console: Console, ticket: str, notes: Sequence[OpenNote]) -> None:
    for number, note in enumerate(notes, 1):
        when = note.written.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        console.write(f"Note {number} of {len(notes)}: written {when}, marker {note.marker}")
    console.write(
        f"Look for these markers in the notes of ticket {ticket} in the helpdesk now. Go on only "
        "if none of them is there; otherwise a note may be stored twice."
    )
    try:
        answer = console.ask("Type the ticket id to record that they are missing: ").strip()
    except EOFError:
        answer = ""
    if answer != ticket:
        raise ReplyRefused("not_confirmed")


def _now() -> datetime:
    return datetime.now(UTC)


def _record_absent(db: Database, args: argparse.Namespace, note: OpenNote) -> bool:
    """One record before the change, so that none is without a trace, and one with its result."""
    audit = AuditTrailWriter(db)
    ids = {"ticket_id": args.ticket, "correlation_id": note.marker, "approved_by": args.by}
    record = {"tool": TOOL, **ids}
    said = {"action": "note_absent", "ledger_status": str(LedgerStatus.AMBIGUOUS)}
    audit.append(args.tenant, DECISION_TYPE, {**record, **said})
    entry, changed = ExecutionLedger(db).try_transition(
        note.key, LedgerStatus.FAILED, {LedgerStatus.AMBIGUOUS}
    )
    action = "note_absent_recorded" if changed else "note_absent_not_recorded"
    result = {"action": action, "ledger_status": str(entry.status)}
    audit.append(args.tenant, DECISION_TYPE, {**record, **result})
    return changed


def _notes_to_settle(db: Database, args: argparse.Namespace) -> list[OpenNote]:
    found = _open_notes(db, args.tenant, args.ticket)
    if not found:
        raise ReplyRefused("no_note_to_settle")
    if any(_now() - note.last_tried < MIN_AGE for note in found):
        raise ReplyRefused("note_is_younger_than_5_minutes")
    return found


def _run(args: argparse.Namespace, console: Console) -> int:
    if args.command == "open":
        return run_notes.show_open(args, console)
    console.require_person()
    if not _APPROVER_ID.fullmatch(args.by):
        raise ReplyRefused("by_must_be_an_opaque_staff_id")
    return run_notes.settle(args, console) if args.command == "settle" else _settle(args, console)


def _settle(args: argparse.Namespace, console: Console) -> int:
    db = Database(args.db)
    found = _notes_to_settle(db, args)
    _checked(console, args.ticket, found)
    settled = sum([_record_absent(db, args, note) for note in found])
    console.write(json.dumps({"ok": settled == len(found), "settled": settled}))
    return 0 if settled == len(found) else 1


def main(argv: Sequence[str], console: Console | None = None) -> int:
    """``argv`` starts with ``note`` (handed over by ``saf-cli``)."""
    try:
        args = _parser().parse_args(argv[1:])
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if not args.db.is_file():
        print(json.dumps({"ok": False, "error": "database not found"}), file=sys.stderr)
        return 2
    try:
        return _run(args, console or Console())
    except ReplyRefused as exc:
        print(json.dumps({"ok": False, "refused": list(exc.reasons)}), file=sys.stderr)
        return 1
