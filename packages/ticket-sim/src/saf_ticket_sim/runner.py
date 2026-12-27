"""Built-in smoke runner for ``ticket-sim run`` (T-05; the real agent arrives with T-06).

For every seeded ticket it reads the bundle, writes one internal note with a correlation id and
the read version (OCC), reconciles an unknown outcome through ``find_note_by_correlation_id``
(never a blind retry), repeats the write to prove idempotency, and records the step in the
local execution ledger and audit trail.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import asdict, dataclass

from saf_adapter_sdk import (
    AdapterError,
    AuthError,
    SilentWriteFailureError,
    StaleContextError,
    TicketSystemAdapter,
    WriteTimeoutUnknownOutcome,
)
from saf_storage_sqlite import Database, append_decision, insert_ledger_step, update_ledger_status

from .localdb import tenant_for

log = logging.getLogger(__name__)
NOTE_BODY = "Support Agent Framework smoke-run note (synthetic, no customer data)."


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    ticket_id: str
    outcome: str  # SUCCEEDED | FAILED | AMBIGUOUS | STALE_CONTEXT_ABORT
    error: str | None = None
    repeat_already_existed: bool | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


async def run_case(
    adapter: TicketSystemAdapter, db: Database, run_id: str, case_id: str, ticket_id: str
) -> CaseResult:
    tenant = tenant_for(run_id)
    cid = f"saf-{run_id}-{case_id}"[:128]
    conn = db.connect("ledger")
    try:
        insert_ledger_step(
            conn,
            tenant_id=tenant,
            idempotency_key=cid,
            step_index=0,
            payload_hash=hashlib.sha256(NOTE_BODY.encode()).hexdigest(),
            correlation_id=cid,
        )
        error: str | None = None
        try:
            bundle = await adapter.get_ticket_bundle(ticket_id)
            await adapter.add_internal_note(ticket_id, NOTE_BODY, cid, bundle.version_token)
            outcome = "SUCCEEDED"
        except StaleContextError:
            outcome, error = "STALE_CONTEXT_ABORT", "StaleContextError"
        except WriteTimeoutUnknownOutcome:
            found = await adapter.find_note_by_correlation_id(ticket_id, cid)
            outcome = "SUCCEEDED" if found is not None else "AMBIGUOUS"
            error = "WriteTimeoutUnknownOutcome"
        except SilentWriteFailureError:
            outcome, error = "FAILED", "SilentWriteFailureError"
        except AuthError:
            raise  # access refused (e.g. a plugin's portal guard): stop the whole run, exit 3
        except AdapterError as exc:
            outcome, error = "FAILED", type(exc).__name__
        repeat = None
        if outcome == "SUCCEEDED":
            again = await adapter.add_internal_note(ticket_id, NOTE_BODY, cid)
            repeat = again.already_existed
        ledger = "FAILED" if outcome == "STALE_CONTEXT_ABORT" else outcome
        update_ledger_status(
            conn, tenant_id=tenant, idempotency_key=cid, step_index=0, status=ledger
        )
        append_decision(
            conn,
            tenant_id=tenant,
            decision_type="smoke_note",
            decision={"case_id": case_id, "outcome": outcome, "error": error},
        )
    finally:
        conn.close()
    log.info("run case=%s ticket=%s outcome=%s", case_id, ticket_id, outcome)
    return CaseResult(case_id, ticket_id, outcome, error, repeat)
