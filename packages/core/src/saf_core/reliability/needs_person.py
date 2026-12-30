"""Which tickets are behind the findings of ``saf-cli health``?

One entry for each: ticket, reason, age and the command that settles it. Everything is only read;
ids, reasons and times are shown, never a text. The replies and the ticket changes are in databases
of their own, which only ``saf.yaml`` names: without it, those that began to be written are still
found by their step in the main database.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace

MOST_SHOWN = 50
MOST_TICKETS = 10
#: While a reply is being sent or a change is being made, nobody needs to look.
WRITING_MIN = 5
NO_COMMAND = "no command: look at the ticket (runbook, section {section})"
#: Ids come from the helpdesk. Only these characters go into a command that a person may copy.
_SAFE = re.compile(r"[A-Za-z0-9_.:/\\-]{1,200}")

_DEAD = """
SELECT run_id AS id, ticket_id, started_at AS since FROM workflow_runs
WHERE tenant_id = :tenant AND fsm_state = 'DEAD_LETTER'
"""
#: The condition is the one of ``health``. The chat has a run with the marker of its note.
_STEPS = """
SELECT l.idempotency_key, l.correlation_id AS id, l.status, l.updated_at AS since,
       l.created_at AS written, r.trigger_event_id AS event, r.ticket_id,
       (SELECT json_extract(a.decision_json, '$.ticket_id') FROM audit_trail_decisions a
        WHERE a.tenant_id = l.tenant_id
          AND json_extract(a.decision_json, '$.idempotency_key') = l.idempotency_key
          AND json_extract(a.decision_json, '$.ticket_id') IS NOT NULL
        ORDER BY a.seq DESC LIMIT 1) AS audited
FROM execution_ledger l LEFT JOIN workflow_runs r ON r.run_id = (
    SELECT run_id FROM workflow_runs
    WHERE tenant_id = l.tenant_id AND trigger_event_id LIKE 'mcp:%'
      AND substr(trigger_event_id, -length(l.correlation_id) - 1) = ':' || l.correlation_id
    ORDER BY started_at DESC LIMIT 1)
WHERE l.tenant_id = :tenant AND (l.status IN ('RECONCILING', 'AMBIGUOUS', 'PARTIAL_FAILURE')
      OR (l.status = 'PENDING' AND (l.lease_expires_at IS NULL OR l.lease_expires_at < :now)))
"""
#: A run that crashed has no record. These were going on when the note was written.
_MAYBE = """
SELECT DISTINCT ticket_id FROM workflow_runs
WHERE tenant_id = :tenant AND trigger_event_id NOT LIKE 'mcp:%' AND started_at <= :written
  AND (finished_at IS NULL OR finished_at >= :written)
ORDER BY started_at DESC
"""
_STOPPED = """
SELECT run_id AS id, ticket_id, trigger_event_id AS event, started_at AS since
FROM workflow_runs w
WHERE tenant_id = :tenant AND finished_at IS NULL AND started_at >= :since AND NOT EXISTS (
    SELECT 1 FROM workflow_runs l WHERE l.tenant_id = w.tenant_id AND l.ticket_id = w.ticket_id
      AND l.trigger_event_id = w.trigger_event_id AND l.finished_at IS NOT NULL
      AND l.started_at > w.started_at)
"""

Rows = Callable[..., list[sqlite3.Row]]
MinutesSince = Callable[[str | None], int | None]


@dataclass(frozen=True)
class Item:
    id: str
    ticket_id: str | None
    reason: str
    age_min: int
    settle_with: str
    possible_tickets: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        shown: dict[str, object] = {"id": self.id, "ticket_id": self.ticket_id}
        if self.possible_tickets:
            shown["possible_tickets"] = list(self.possible_tickets)
        return {
            **shown,
            "reason": self.reason,
            "age_min": self.age_min,
            "settle_with": self.settle_with,
        }


@dataclass(frozen=True)
class Commands:
    """The commands with the values of this installation."""

    tenant: str
    database: str
    config: str = "saf.yaml"

    def _of_runs(self, command: str, *rest: str) -> str:
        where = ("--tenant", _argument(self.tenant, "TENANT"), "--db", _argument(self.database))
        return " ".join(("saf-cli", command, *where, *rest))

    def replay(self, run_id: str) -> str:
        return self._of_runs("dlq replay", "--run-id", _argument(run_id, "RUN_ID"))

    def settle_run_note(self, marker: str, ticket_known: bool) -> str:
        ticket = () if ticket_known else ("--ticket", "TICKET_ID")
        seen = ("--marker", _argument(marker, "MARKER"), "--found", "--by", "STAFF_ID", *ticket)
        return self._of_runs("note settle", *seen) + " (or --missing instead of --found)"

    def note_absent(self, ticket: str | None) -> str:
        whose = ("--ticket", _argument(ticket or "", "TICKET_ID"), "--by", "STAFF_ID")
        return self._of_runs("note absent", *whose) + " (only if the note is not there)"

    def _of_draft(self, group: str, draft: str, state: str, outcomes: str) -> str:
        which = f"--config {_argument(self.config)} --{group}-id {_argument(draft, 'ID')}"
        if state == "AMBIGUOUS":
            return f"saf-cli {group} resolve {which} --approver STAFF_ID --outcome {outcomes}"
        return f"saf-cli {group} check {which}"

    def reply(self, reply_id: str, state: str) -> str:
        return self._of_draft("reply", reply_id, state, "delivered|not-delivered")

    def change(self, change_id: str, state: str) -> str:
        return self._of_draft("change", change_id, state, "applied|not-applied")


def _argument(value: str, placeholder: str = "PATH") -> str:
    """A path with a space gets quotes; everything unusual is left for the person to fill in."""
    if _SAFE.fullmatch(value):
        return value
    if placeholder == "PATH" and _SAFE.fullmatch(value.replace(" ", "_")):
        return f'"{value}"'
    return placeholder


@dataclass(frozen=True)
class _Finder:
    rows: Rows
    minutes_since: MinutesSince
    commands: Commands

    def _age(self, row: sqlite3.Row) -> int:
        return self.minutes_since(str(row["since"])) or 0

    def set_aside(self) -> Iterable[Item]:
        for row in self.rows(_DEAD):
            settle = self.commands.replay(row["id"])
            yield Item(row["id"], row["ticket_id"], "set_aside", self._age(row), settle)

    def unclear_writes(self) -> Iterable[Item]:
        for row in self.rows(_STEPS):
            yield self._step(row)

    def _step(self, row: sqlite3.Row) -> Item:
        name = str(row["id"])
        ticket = row["ticket_id"] or row["audited"]
        item = Item(name, ticket, "unclear_note", self._age(row), NO_COMMAND.format(section=2))
        # The kind of a reply and a change is in its id; a note of a run has the marker of its step.
        if name.startswith("reply_"):
            check = self.commands.reply(name, "UNKNOWN")
            return replace(item, reason="unclear_reply", settle_with=check)
        if name.startswith("change_"):
            check = self.commands.change(name, "UNKNOWN")
            return replace(item, reason="unclear_change", settle_with=check)
        if name == f"saf-{str(row['idempotency_key'])[:24]}":
            settle = self.commands.settle_run_note(name, ticket is not None)
            return replace(item, settle_with=settle, possible_tickets=self._maybe(row, ticket))
        if row["status"] == "AMBIGUOUS" and str(row["event"]).startswith("mcp:save_engineer_note:"):
            return replace(item, settle_with=self.commands.note_absent(ticket))
        return item

    def _maybe(self, row: sqlite3.Row, ticket: str | None) -> tuple[str, ...]:
        if ticket is not None:
            return ()
        going_on = self.rows(_MAYBE, written=row["written"])
        return tuple(str(r["ticket_id"]) for r in going_on if r["ticket_id"])[:MOST_TICKETS]

    def stopped_runs(self, grace_min: float, unclear: Sequence[Item]) -> Iterable[Item]:
        """A chat call that stopped while it wrote is in the list already, with its note."""
        listed = {item.id for item in unclear}
        for row in self.rows(_STOPPED):
            age, event = self._age(row), str(row["event"])
            if age < grace_min or (event.startswith("mcp:") and event.split(":", 2)[2] in listed):
                continue
            settle = NO_COMMAND.format(section=6)
            yield Item(row["id"], row["ticket_id"], "run_without_an_end", age, settle)


def in_main_database(
    rows: Rows, minutes_since: MinutesSince, commands: Commands, grace_min: float
) -> list[Item]:
    finder = _Finder(rows, minutes_since, commands)
    unclear = list(finder.unclear_writes())
    return [*finder.set_aside(), *unclear, *finder.stopped_runs(grace_min, unclear)]


@dataclass(frozen=True)
class DraftTable:
    """Where the replies or the ticket changes are. Constants of this program, no user input."""

    table: str
    id_column: str
    reason: str
    #: The name of their count in the report.
    number: str
    states: tuple[str, ...]


def open_drafts(
    conn: sqlite3.Connection, tenant: str, where: DraftTable, minutes_since: MinutesSince
) -> list[tuple[Item, str]]:
    """Each with its state. ``settle_with`` is still empty: only the caller has the commands."""
    marks = ", ".join("?" for _ in where.states)
    sql = (
        f"SELECT {where.id_column} AS id, ticket_id, state, updated_at FROM {where.table} "  # noqa: S608
        f"WHERE tenant_id = ? AND state IN ({marks})"
    )
    found = []
    for row in conn.execute(sql, (tenant, *where.states)):
        age = minutes_since(str(row["updated_at"])) or 0
        if age >= WRITING_MIN or row["state"] == "AMBIGUOUS":
            item = Item(row["id"], row["ticket_id"], where.reason, age, "")
            found.append((item, str(row["state"])))
    return found


def shown(items: Iterable[Item]) -> dict[str, object]:
    """Oldest first; one entry for each id, and the last one counts: it knows the state."""
    once = {item.id: item for item in items}
    ordered = sorted(once.values(), key=lambda item: (-item.age_min, item.id))
    return {
        "needs_a_person": [item.as_dict() for item in ordered[:MOST_SHOWN]],
        "needs_a_person_not_shown": max(0, len(ordered) - MOST_SHOWN),
    }
