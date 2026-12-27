"""Run bookkeeping in SQLite: ``workflow_runs`` progress, the execution ledger and the audit trail.

Mode A writes use ``saf_core.reliability.ExecutionLedger``; ``ledger_pending`` / ``ledger_status``
remain for the MCP Mode B write tools until they move to the shared ledger (T-12 notes).

Only IDs, labels, counts and hashes are stored (Zero-PII, ADR-010). ``workflow_runs`` has no
update helper in storage-sqlite yet, so progress updates use one parameterised statement here.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from saf_storage_sqlite import (
    Database,
    IdempotencyPayloadMismatchError,
    insert_ledger_step,
    insert_workflow_run,
    update_ledger_status,
)

from ..reliability.audit_trail import AuditTrailWriter

_UPDATE_RUN = (
    "UPDATE workflow_runs SET fsm_state = :state, estimated_cost_usd = :cost, "
    "currency = :currency, pricing_version = :pricing_version, "
    "error_code = :error, retry_count = :retries, degraded_mode = :degraded, "
    "finished_at = :finished WHERE run_id = :run_id"
)

_SAME_EVENT_RUN = (
    "SELECT 1 FROM workflow_runs WHERE tenant_id = ? AND ticket_id = ? AND trigger_event_id = ? "
    "AND run_id != ? LIMIT 1"
)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RunStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._audit = AuditTrailWriter(db)

    def start(self, run_id: str, tenant_id: str, ticket_id: str, event_id: str) -> None:
        conn = self._db.connect("default")
        try:
            insert_workflow_run(
                conn,
                {
                    "run_id": run_id,
                    "tenant_id": tenant_id,
                    "trigger_event_id": event_id,
                    "ticket_id": ticket_id,
                    "fsm_state": "INGEST",
                    "autonomy_phase": "stage_1a_internal_note",
                    "started_at": datetime.now(UTC).isoformat(),
                },
            )
        finally:
            conn.close()

    def progress(self, run_id: str, state: str, **fields: Any) -> None:
        params = {
            "run_id": run_id,
            "state": state,
            "cost": fields.get("cost"),
            "currency": fields.get("currency"),
            "pricing_version": fields.get("pricing_version"),
            "error": fields.get("error_code"),
            "retries": int(fields.get("retries", 0)),
            "degraded": int(bool(fields.get("degraded"))),
            "finished": fields.get("finished"),
        }
        conn = self._db.connect("default")
        try:
            conn.execute(_UPDATE_RUN, params)
        finally:
            conn.close()

    def delivered_before(self, run_id: str, tenant_id: str, ticket_id: str, event_id: str) -> bool:
        """Another run of the same trigger event exists (a redelivery, not a new change)."""
        conn = self._db.connect("default")
        try:
            row = conn.execute(_SAME_EVENT_RUN, (tenant_id, ticket_id, event_id, run_id)).fetchone()
        finally:
            conn.close()
        return row is not None

    def ledger_pending(self, tenant_id: str, key: str, correlation_id: str) -> None:
        conn = self._db.connect("ledger")
        try:
            insert_ledger_step(
                conn,
                tenant_id=tenant_id,
                idempotency_key=key,
                step_index=0,
                payload_hash=sha256(f"{correlation_id}:internal_note"),
                correlation_id=correlation_id,
            )
        except IdempotencyPayloadMismatchError:
            pass  # same key, other payload: the correlation check still prevents a 2nd note
        finally:
            conn.close()

    def ledger_status(self, tenant_id: str, key: str, status: str, note_id: str | None) -> None:
        conn = self._db.connect("ledger")
        try:
            update_ledger_status(
                conn,
                tenant_id=tenant_id,
                idempotency_key=key,
                step_index=0,
                status=status,
                external_result_ref=note_id,
            )
        finally:
            conn.close()

    def audit(
        self,
        tenant_id: str,
        run_id: str,
        decision: Mapping[str, Any],
        decision_type: str = "fsm_run",
    ) -> str:
        """Append to the tenant's hash chain through the Zero-PII ``AuditTrailWriter`` (T-12);
        shared by Mode A and the MCP write tools."""
        return self._audit.append(tenant_id, decision_type, decision, run_id=run_id)
