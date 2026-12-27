"""Local SQLite state of a simulation run: seed past audit events, clean a test tenant (T-05)."""

from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from saf_storage_sqlite import TABLES, Database

from .cases import SimCase

TEST_MODE_ENV = "SAF_TEST_MODE"
IMMUTABLE = "audit_trail_decisions"
_GUARD_TRIGGERS = (
    ("audit_trail_decisions_no_update", "UPDATE"),
    ("audit_trail_decisions_no_delete", "DELETE"),
)


def tenant_for(run_id: str) -> str:
    return f"sim_{run_id}"


def seed_audit_events(
    db: Database,
    run_id: str,
    cases: list[SimCase],
    tickets: dict[str, str],
    now: datetime | None = None,
) -> int:
    """Past events from the fixtures, which the helpdesk cannot back-date (FR-05-06)."""
    base = now or datetime.now(UTC)
    rows = [
        (
            tenant_for(run_id),
            tickets[c.case_id],
            str(e.get("event_type", "other")),
            (base + timedelta(hours=float(e.get("offset_hours", 0)))).isoformat(),
            str(e.get("actor_role", "")) or None,
            int(bool(e.get("is_agent_action"))),
            None,
            None,
        )
        for c in cases
        if c.case_id in tickets
        for e in c.audit_events
    ]
    conn = db.connect("ledger")
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.executemany(
            "INSERT INTO audit_events (tenant_id, ticket_id, event_type, occurred_at, "
            "actor_ref, is_agent_action, correlation_id, payload_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.execute("COMMIT")
    finally:
        conn.close()
    return len(rows)


def cleanup_tenant(db: Database, run_id: str, blob_dir: Path | None = None) -> dict[str, int]:
    """Delete the test tenant from all 11 tables; the audit trail only with SAF_TEST_MODE=1."""
    tenant = tenant_for(run_id)
    removed: dict[str, int] = {}
    conn = db.connect("ledger")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for table in TABLES:
                if table == IMMUTABLE:
                    if os.environ.get(TEST_MODE_ENV) != "1":
                        continue
                    removed[table] = _delete_immutable(conn, tenant)
                    continue
                cur = conn.execute(
                    f"DELETE FROM {table} WHERE tenant_id = ?",  # noqa: S608
                    (tenant,),
                )
                removed[table] = cur.rowcount
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()
    if blob_dir is not None and blob_dir.is_dir():
        shutil.rmtree(blob_dir)
    return removed


def _delete_immutable(conn: sqlite3.Connection, tenant: str) -> int:
    """Dev-only: lift the append-only triggers inside this transaction, then restore them."""
    sql = {
        name: conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?", (name,)
        ).fetchone()[0]
        for name, _ in _GUARD_TRIGGERS
    }
    for name, _ in _GUARD_TRIGGERS:
        conn.execute(f"DROP TRIGGER {name}")
    cur = conn.execute(f"DELETE FROM {IMMUTABLE} WHERE tenant_id = ?", (tenant,))  # noqa: S608
    for name, _ in _GUARD_TRIGGERS:
        conn.execute(sql[name])
    return cur.rowcount
