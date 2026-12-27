"""Dead-letter queue for poisoned tickets (T-13 FR-13-03, ADR-008).

A ticket whose data cannot be parsed or normalised fails every run. Each such run is closed in
``workflow_runs`` with ``error_code = TICKET_PARSE_ERROR``; the failures are counted per
(``tenant_id``, ``ticket_id``, ``trigger_event_id``). The run that reaches ``max_attempts`` (3)
is closed with ``fsm_state = DEAD_LETTER`` and the event is no longer processed, so the rest of the
queue keeps flowing. ``saf-cli dlq replay`` (an explicit admin action) marks the counted runs
``DLQ_REPLAYED`` — the counter starts again at zero — and the next delivery processes the ticket.

Only IDs, labels, counts and timestamps are stored or listed (Zero-PII, ADR-010). Nothing here
knows which helpdesk the ticket comes from.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass

from saf_storage_sqlite import Database

from ..reliability.audit_trail import AuditTrailWriter

TICKET_PARSE_ERROR = "TICKET_PARSE_ERROR"
DEAD_LETTER = "DEAD_LETTER"
DLQ_REPLAYED = "DLQ_REPLAYED"
DLQ_REPLAY_DECISION = "DLQ_REPLAY"
MAX_ATTEMPTS = 3

# Static SQL (no string building); every value is a bound parameter.
_COUNT_FAILURES = (
    "SELECT COUNT(*) FROM workflow_runs WHERE tenant_id = ? AND ticket_id = ? "
    "AND trigger_event_id = ? AND error_code = 'TICKET_PARSE_ERROR' "
    "AND fsm_state IN ('DONE', 'DEAD_LETTER')"
)
_LAST_ERRORS = (
    "SELECT error_code FROM workflow_runs WHERE tenant_id = ? AND ticket_id = ? "
    "ORDER BY rowid DESC LIMIT CAST(? AS INTEGER)"
)
_IS_DEAD = (
    "SELECT 1 FROM workflow_runs WHERE tenant_id = ? AND ticket_id = ? "
    "AND trigger_event_id = ? AND fsm_state = 'DEAD_LETTER' LIMIT 1"
)
_DEAD_ROWS = (
    "SELECT run_id, ticket_id, trigger_event_id, error_code, started_at FROM workflow_runs "
    "WHERE tenant_id = ? AND fsm_state = 'DEAD_LETTER'"
)
_DEAD_ROWS_ORDERED = _DEAD_ROWS + " ORDER BY started_at, run_id"
_DEAD_ROW_BY_ID = _DEAD_ROWS + " AND run_id = ?"
_REPLAY = (
    "UPDATE workflow_runs SET fsm_state = 'DLQ_REPLAYED' WHERE tenant_id = ? AND ticket_id = ? "
    "AND trigger_event_id = ? AND error_code = 'TICKET_PARSE_ERROR' "
    "AND fsm_state IN ('DONE', 'DEAD_LETTER')"
)


class TicketParseError(Exception):
    """The ticket's data could not be parsed or normalised (counted by the DLQ)."""

    code = TICKET_PARSE_ERROR

    def __init__(self, cause: BaseException) -> None:
        super().__init__(f"ticket data could not be processed: {type(cause).__name__}")
        self.cause_type = type(cause).__name__


@contextmanager
def parsing_ticket_data() -> Iterator[None]:
    """Marks the code that parses or normalises one ticket's data. Only the errors bad data
    causes there count (pydantic ``ValidationError`` and ``UnicodeError`` are ``ValueError``s);
    timeouts, database errors and errors elsewhere stay unexpected (INTERNAL_ERROR)."""
    try:
        yield
    except (ValueError, KeyError) as exc:
        raise TicketParseError(exc) from exc


@dataclass(frozen=True)
class EventRef:
    tenant_id: str
    ticket_id: str
    trigger_event_id: str

    def params(self) -> tuple[str, str, str]:
        return (self.tenant_id, self.ticket_id, self.trigger_event_id)


@dataclass(frozen=True)
class DeadLetterEntry:
    """What ``dlq list`` shows: metadata only, never ticket text."""

    run_id: str
    external_ticket_id: str
    error_code: str
    attempts: int
    created_at: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class DeadLetterQueue:
    def __init__(self, db: Database, max_attempts: int = MAX_ATTEMPTS) -> None:
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self._db = db
        self.max_attempts = max_attempts

    def _query(self, sql: str, params: tuple[str, ...]) -> list[sqlite3.Row]:
        conn = self._db.connect("default")
        try:
            conn.row_factory = sqlite3.Row
            return list(conn.execute(sql, params).fetchall())
        finally:
            conn.close()

    def is_dead(self, ref: EventRef) -> bool:
        return bool(self._query(_IS_DEAD, ref.params()))

    def failures(self, ref: EventRef) -> int:
        """Closed failed attempts of this event since the last replay."""
        return int(self._query(_COUNT_FAILURES, ref.params())[0][0])

    def only_errors(self, ref: EventRef, error_codes: Collection[str]) -> bool:
        """Did the last ``max_attempts`` runs of this ticket, of any event, all fail with one of
        these codes?"""
        params = (ref.tenant_id, ref.ticket_id, str(self.max_attempts))
        codes = [row["error_code"] for row in self._query(_LAST_ERRORS, params)]
        return len(codes) == self.max_attempts and all(code in error_codes for code in codes)

    def entries(self, tenant_id: str) -> list[DeadLetterEntry]:
        rows = self._query(_DEAD_ROWS_ORDERED, (tenant_id,))
        return [self._entry(tenant_id, row) for row in rows]

    def _entry(self, tenant_id: str, row: sqlite3.Row) -> DeadLetterEntry:
        ref = EventRef(tenant_id, str(row["ticket_id"]), str(row["trigger_event_id"]))
        return DeadLetterEntry(
            run_id=str(row["run_id"]),
            external_ticket_id=ref.ticket_id,
            error_code=str(row["error_code"]),
            attempts=self.failures(ref),
            created_at=str(row["started_at"]),
        )

    def replay(self, tenant_id: str, run_id: str) -> DeadLetterEntry | None:
        """Reset the counter of a dead-lettered event; ``None`` when ``run_id`` is not a
        DEAD_LETTER run of this tenant. The replay is recorded in the audit trail."""
        rows = self._query(_DEAD_ROW_BY_ID, (tenant_id, run_id))
        if not rows:
            return None
        entry = self._entry(tenant_id, rows[0])
        ref = EventRef(tenant_id, entry.external_ticket_id, str(rows[0]["trigger_event_id"]))
        conn = self._db.connect("default")
        try:
            conn.execute(_REPLAY, ref.params())
        finally:
            conn.close()
        decision = {
            "ticket_id": entry.external_ticket_id,
            "outcome": DLQ_REPLAYED,
            "error_code": entry.error_code,
        }
        AuditTrailWriter(self._db).append(tenant_id, DLQ_REPLAY_DECISION, decision, run_id=run_id)
        return entry
