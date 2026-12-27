"""A ticket that this engineer worked on is no longer available: deleted, moved, or the access
ended (issue #97). What was open for it here ends in a defined state, with one audit record each.
Nothing is written to the helpdesk or sent.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING

from saf_core.changes.store import DECISION_TYPE as CHANGE
from saf_core.gone import TICKET_UNAVAILABLE
from saf_core.reliability import AuditTrailWriter, LedgerStatus
from saf_core.reliability.ledger import LedgerEntry
from saf_core.replies.desk import DECISION_TYPE as REPLY

if TYPE_CHECKING:
    from .service import McpBackend

L = LedgerStatus
_OPEN = (L.PENDING, L.RECONCILING, L.AMBIGUOUS)


@dataclass(frozen=True)
class OwnWork:
    """What the audit trail says that this engineer did on the ticket."""

    notes: frozenset[str]
    replies: frozenset[str]


def own_work(backend: McpBackend, ticket_id: str) -> OwnWork | None:
    """``None``: nothing. Then the ticket gets the answer of one that never existed, so nobody
    learns of a ticket that only a colleague may see. Also ``None`` without ``mcp.staff_ref``: the
    records then do not say whose work it was. The automatic runner never writes a ``staff_ref``."""
    auth = backend.auth
    if auth.staff_ref is None:
        return None
    conn = backend.db.connect("ledger")
    try:
        rows = conn.execute(
            "SELECT DISTINCT decision_type, json_extract(decision_json, '$.correlation_id') "
            "FROM audit_trail_decisions WHERE tenant_id = ? "
            "AND decision_type NOT IN ('ticket_access', ?) "
            "AND json_extract(decision_json, '$.ticket_id') = ? "
            "AND json_extract(decision_json, '$.staff_ref') = ?",
            (auth.tenant_id, CHANGE, ticket_id, auth.staff_ref),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return None
    return OwnWork(
        frozenset(str(ref) for kind, ref in rows if ref and kind != REPLY),
        frozenset(str(ref) for kind, ref in rows if ref and kind == REPLY),
    )


def end_open_work(backend: McpBackend, ticket_id: str, work: OwnWork) -> int:
    """How many open notes and waiting replies were ended. A reply that may already have been sent
    stays as it is: only a person can say what the customer got."""
    ended = sum(_end_note(backend, ticket_id, entry) for entry in _open_notes(backend, work.notes))
    if backend.replies is not None:
        ended += backend.replies.end_waiting(ticket_id, work.replies, TICKET_UNAVAILABLE)
    return ended


def _open_notes(backend: McpBackend, markers: Collection[str]) -> list[LedgerEntry]:
    conn = backend.db.connect()
    try:
        rows = conn.execute(
            "SELECT * FROM execution_ledger WHERE tenant_id = ? "
            "AND correlation_id IN (SELECT value FROM json_each(?)) "
            "AND status IN (SELECT value FROM json_each(?))",
            (
                backend.auth.tenant_id,
                json.dumps(sorted(markers)),
                json.dumps([str(s) for s in _OPEN]),
            ),
        ).fetchall()
    finally:
        conn.close()
    return [LedgerEntry.from_row(row) for row in rows]


def _end_note(backend: McpBackend, ticket_id: str, entry: LedgerEntry) -> bool:
    """FAILED: a repeat would look for the note before it writes, so there is never a second one.
    A write that is running now is left alone."""
    ledger = backend.ledger
    if entry.status == L.PENDING:
        ledger.recover_expired(entry.key, 0)
    done, changed = ledger.try_transition(entry.key, L.FAILED, {L.RECONCILING, L.AMBIGUOUS})
    if not changed:
        return False
    record = {
        "action": TICKET_UNAVAILABLE,
        "ticket_id": ticket_id,
        "correlation_id": entry.correlation_id,
        "idempotency_key": entry.key.idempotency_key,
        "ledger_status": str(done.status),
        "reasons": ["note_outcome_unknown"],
        "staff_ref": backend.auth.staff_ref,
    }
    given = {name: value for name, value in record.items() if value is not None}
    AuditTrailWriter(backend.db).append(backend.auth.tenant_id, "ticket_unavailable", given)
    return True
