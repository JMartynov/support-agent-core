"""Which tickets are behind the findings of ``saf-cli health``?

One entry for each: ticket, reason, age and the command that settles it. Everything is only read;
ids, reasons and times are shown, never a text. The replies and the ticket changes are in databases
of their own, which only ``saf.yaml`` names: without it, those that began to be written are still
found by their step in the main database.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace

MOST_SHOWN = 50
MOST_TICKETS = 10
#: While a reply is being sent or a change is being made, nobody needs to look.
WRITING_MIN = 5
#: A warning note of the chat has the marker of its run with this ending.
WARNING_SUFFIX = ".warn"
NO_COMMAND = "no command: look at the ticket (runbook, section {section})"
#: Ids come from the helpdesk. Only these characters go into a command that a person may copy.
_SAFE = re.compile(r"[A-Za-z0-9_.:/\\][A-Za-z0-9_.:/\\-]{0,199}")

_DEAD = """
SELECT run_id AS id, ticket_id, started_at AS since FROM workflow_runs
WHERE tenant_id = :tenant AND fsm_state = 'DEAD_LETTER'
"""
#: A step that nobody goes on with. A PENDING step with a lease is being written at this moment. A
#: reply or change that stopped before it began has a closed step: it was not sent or made.
UNCLEAR_STEP = """
tenant_id = :tenant AND (status IN ('RECONCILING', 'AMBIGUOUS')
    OR (status = 'PARTIAL_FAILURE' AND COALESCE(correlation_id, '') NOT GLOB 'reply_*'
        AND COALESCE(correlation_id, '') NOT GLOB 'change_*')
    OR (status = 'PENDING' AND (lease_expires_at IS NULL OR lease_expires_at < :now)))
"""
_STEPS = f"""
SELECT idempotency_key, correlation_id AS id, status, updated_at AS since, created_at AS written
FROM execution_ledger WHERE {UNCLEAR_STEP} ORDER BY updated_at
"""  # noqa: S608 - a constant of this file
#: One look at all runs and all records for all open steps: these tables have no index for it.
_CHAT_RUNS = """
SELECT ticket_id, trigger_event_id AS event FROM workflow_runs
WHERE tenant_id = :tenant AND trigger_event_id LIKE 'mcp:%' ORDER BY started_at
"""
_AUDITED = """
SELECT json_extract(decision_json, '$.idempotency_key') AS key,
       json_extract(decision_json, '$.ticket_id') AS ticket_id
FROM audit_trail_decisions
WHERE tenant_id = :tenant AND json_extract(decision_json, '$.ticket_id') IS NOT NULL
  AND json_extract(decision_json, '$.idempotency_key') IN (SELECT value FROM json_each(:keys))
ORDER BY seq
"""
#: A run that crashed has no record. These were going on when the note was written.
_MAYBE = """
SELECT DISTINCT ticket_id FROM workflow_runs
WHERE tenant_id = :tenant AND trigger_event_id NOT LIKE 'mcp:%' AND started_at <= :written
  AND (finished_at IS NULL OR finished_at >= :written)
ORDER BY started_at DESC
"""
_NO_END = """
SELECT run_id AS id, ticket_id, trigger_event_id AS event, started_at AS since
FROM workflow_runs WHERE tenant_id = :tenant AND finished_at IS NULL ORDER BY started_at
"""
_ENDED_LATER = """
SELECT run_id AS id, ticket_id, trigger_event_id AS event, started_at AS since, fsm_state,
       error_code
FROM workflow_runs WHERE tenant_id = :tenant AND finished_at IS NOT NULL AND started_at > :oldest
"""
_OUTCOMES = """
SELECT run_id, json_extract(decision_json, '$.outcome') AS outcome FROM audit_trail_decisions
WHERE tenant_id = :tenant AND run_id IN (SELECT value FROM json_each(:runs))
"""
#: With the time at which the note was written.
_SETTLED = """
SELECT DISTINCT json_extract(a.decision_json, '$.ticket_id') AS ticket_id, l.created_at AS written
FROM audit_trail_decisions a JOIN execution_ledger l ON l.tenant_id = a.tenant_id
  AND l.idempotency_key = json_extract(a.decision_json, '$.idempotency_key')
WHERE a.tenant_id = :tenant AND a.decision_type = 'note_settled' AND a.created_at > :oldest
  AND json_extract(a.decision_json, '$.action') IN ('note_found_recorded', 'note_missing_recorded')
"""
#: A ticket has one run at a time, so the newest one before the note wrote it.
_WRITER = """
SELECT run_id FROM workflow_runs
WHERE tenant_id = :tenant AND ticket_id = :ticket AND trigger_event_id NOT LIKE 'mcp:%'
  AND started_at <= :written ORDER BY started_at DESC LIMIT 1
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
    remark: str | None = None
    #: Not shown: the run that wrote the note.
    run_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        shown: dict[str, object] = {"id": self.id, "ticket_id": self.ticket_id}
        if self.possible_tickets:
            shown["possible_tickets"] = list(self.possible_tickets)
        shown |= {"reason": self.reason, "age_min": self.age_min, "settle_with": self.settle_with}
        return shown | ({"remark": self.remark} if self.remark else {})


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
        return self._of_runs("note settle", *seen)

    def note_absent(self, ticket: str | None) -> str:
        whose = ("--ticket", _argument(ticket or "", "TICKET_ID"), "--by", "STAFF_ID")
        return self._of_runs("note absent", *whose)

    def _of_draft(self, group: str, draft: str, state: str) -> str:
        which = f"--config {_argument(self.config)} --{group}-id {_argument(draft, 'ID')}"
        if state == "AMBIGUOUS":
            return f"saf-cli {group} resolve {which} --approver STAFF_ID --outcome OUTCOME"
        return f"saf-cli {group} check {which}"

    def close_case(self, case_id: str) -> str:
        which = f"--config {_argument(self.config)} --case {_argument(case_id, 'ID')}"
        return f"saf-cli case close {which} --by STAFF_ID"

    def reply(self, reply_id: str, state: str) -> str:
        return self._of_draft("reply", reply_id, state)

    def change(self, change_id: str, state: str) -> str:
        return self._of_draft("change", change_id, state)


def _argument(value: str, placeholder: str = "PATH") -> str:
    """A path with a space gets quotes; everything unusual is left for the person to fill in."""
    if _SAFE.fullmatch(value):
        return value
    if placeholder == "PATH" and _SAFE.fullmatch(value.replace(" ", "_")):
        return f'"{value}"'
    return placeholder


def _marker(event: str) -> str:
    """``mcp:<tool>:<marker>``"""
    return event.rpartition(":")[2]


def _context(marker: str) -> str:
    """An engineer's note is ``<marker>.eng.<hash>``; its warning note is ``<marker>.warn``."""
    return marker.removesuffix(WARNING_SUFFIX).partition(".eng.")[0]


def _writer(rows: Rows, ticket: str, written: str) -> str | None:
    """The automatic run that wrote the note of a ticket at this time."""
    found = rows(_WRITER, ticket=ticket, written=written)
    return found[0]["run_id"] if found else None


def _is_answer(run: sqlite3.Row, outcome: str | None) -> bool:
    """Did this later run do the work of the one that stopped? One that failed did not. An open
    note and an event that was set aside are findings of their own."""
    if run["fsm_state"] == "DEAD_LETTER" or outcome in ("SUCCEEDED", "AMBIGUOUS"):
        return True
    is_chat = str(run["event"]).startswith("mcp:")
    return run["error_code"] is None and (is_chat or outcome == "SKIPPED")


def runs_without_an_end(rows: Rows) -> list[sqlite3.Row]:
    """The oldest first, without those whose event was answered later or whose note was settled."""
    stopped = rows(_NO_END)
    if not stopped:
        return []
    events = {(run["ticket_id"], run["event"]) for run in stopped}
    oldest = stopped[0]["since"]
    later = [
        run
        for run in rows(_ENDED_LATER, oldest=oldest)
        if (run["ticket_id"], run["event"]) in events
    ]
    outcomes = {}
    if later:
        ids = json.dumps([run["id"] for run in later])
        outcomes = {row["run_id"]: row["outcome"] for row in rows(_OUTCOMES, runs=ids)}
    answered: dict[tuple[str, str], str] = {}
    for run in later:
        if _is_answer(run, outcomes.get(run["id"])):
            event = (run["ticket_id"], run["event"])
            answered[event] = max(answered.get(event, ""), run["since"])
    settled = {
        _writer(rows, row["ticket_id"], row["written"]) for row in rows(_SETTLED, oldest=oldest)
    }

    def is_open(run: sqlite3.Row) -> bool:
        answer = answered.get((run["ticket_id"], run["event"]), "")
        return run["id"] not in settled and bool(run["since"] >= answer)

    return [run for run in stopped if is_open(run)]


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
        steps = self.rows(_STEPS)
        if not steps:
            return
        runs = self.rows(_CHAT_RUNS)
        chat = {_context(_marker(run["event"])): run for run in runs}
        chat |= {_marker(run["event"]): run for run in runs}
        keys = json.dumps([step["idempotency_key"] for step in steps])
        audited = {row["key"]: row["ticket_id"] for row in self.rows(_AUDITED, keys=keys)}
        for place, step in enumerate(steps):
            marker = str(step["id"])
            run = chat.get(marker) or chat.get(_context(marker))
            ticket = run["ticket_id"] if run else audited.get(step["idempotency_key"])
            tool = str(run["event"]) if run else ""
            # Only the oldest are shown, so only they need the look at the runs of that time.
            maybe = self._maybe(step) if ticket is None and place < MOST_SHOWN else ()
            yield self._step(step, ticket, tool, maybe)

    def _step(
        self, row: sqlite3.Row, ticket: str | None, tool: str, maybe: tuple[str, ...]
    ) -> Item:
        name = str(row["id"])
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
            remark = "Is the note missing? Then --missing instead of --found."
            writer = _writer(self.rows, maybe[0], row["written"]) if len(maybe) == 1 else None
            return replace(
                item, settle_with=settle, possible_tickets=maybe, remark=remark, run_id=writer
            )
        is_note = tool.startswith("mcp:save_engineer_note:") and not name.endswith(WARNING_SUFFIX)
        if row["status"] == "AMBIGUOUS" and is_note:
            settle = self.commands.note_absent(ticket)
            return replace(item, settle_with=settle, remark="Only if the note is not there.")
        return item

    def _maybe(self, step: sqlite3.Row) -> tuple[str, ...]:
        going_on = self.rows(_MAYBE, written=step["written"])
        return tuple(str(r["ticket_id"]) for r in going_on if r["ticket_id"])[:MOST_TICKETS]

    def stopped_runs(
        self, runs: Sequence[sqlite3.Row], grace_min: float, unclear: Sequence[Item]
    ) -> Iterable[Item]:
        """One that stopped while it wrote is in the list already, with its note."""
        notes = {item.id for item in unclear}
        warnings = {_context(name) for name in notes if name.endswith(WARNING_SUFFIX)}
        writers = {item.run_id for item in unclear}
        for run in runs:
            age, event = self._age(run), str(run["event"])
            listed = run["id"] in writers
            if event.startswith("mcp:"):
                listed = _marker(event) in notes or _context(_marker(event)) in warnings
            if age >= grace_min and not listed:
                settle = NO_COMMAND.format(section=6)
                yield Item(run["id"], run["ticket_id"], "run_without_an_end", age, settle)


def in_main_database(
    rows: Rows,
    minutes_since: MinutesSince,
    commands: Commands,
    stopped: Sequence[sqlite3.Row],
    grace_min: float,
) -> list[Item]:
    """``stopped``: the runs without an end that are not too old to be looked at."""
    finder = _Finder(rows, minutes_since, commands)
    unclear = list(finder.unclear_writes())
    return [*finder.set_aside(), *unclear, *finder.stopped_runs(stopped, grace_min, unclear)]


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


def open_questions(
    conn: sqlite3.Connection, tenant: str, commands: Commands, minutes_since: MinutesSince
) -> list[Item]:
    """What only the run knew that asked for a person (``human_cases``)."""
    rows = conn.execute(
        "SELECT case_id, ticket_id, reason, opened_at FROM human_cases "
        "WHERE tenant_id = ? AND source = 'run' AND closed_at IS NULL",
        (tenant,),
    )
    return [
        Item(
            row["case_id"],
            row["ticket_id"],
            row["reason"],
            minutes_since(str(row["opened_at"])) or 0,
            commands.close_case(row["case_id"]),
        )
        for row in rows
    ]


def shown(items: Iterable[Item]) -> dict[str, object]:
    """Oldest first; one entry for each id, and the last one counts: it knows the state."""
    once = {item.id: item for item in items}
    ordered = sorted(once.values(), key=lambda item: (-item.age_min, item.id))
    return {
        "needs_a_person": [item.as_dict() for item in ordered[:MOST_SHOWN]],
        "needs_a_person_not_shown": max(0, len(ordered) - MOST_SHOWN),
    }
