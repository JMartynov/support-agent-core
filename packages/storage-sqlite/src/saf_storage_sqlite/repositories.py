"""Parameterised repositories; the agent never runs raw SQL (T-04 section 7)."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .errors import IdempotencyPayloadMismatchError, PersonalDataInAuditError

GENESIS_HASH = "0" * 64
#: Letters of any script count (issue #199): every character outside ASCII is taken for one. This
#: package has no dependencies, so it cannot use the definition of the adapter SDK.
_EMAIL_RE = re.compile(
    r"(?<=[A-Za-z0-9._%+\-\x80-\U0010ffff])[@\uff20\ufe6b]"
    r"(?:[A-Za-z0-9.-]|[^\x00-\x7f\uff20\ufe6b])+\.(?:[A-Za-z]|[^\x00-\x7f]){2,}"
)
# International notation only ("+" then 8-15 digits with optional spaces, dots, dashes or brackets):
# dates, epochs, amounts, versions and UUIDs never start with "+", so they are not refused.
_PHONE_RE = re.compile(r"(?<![\w+])\+\d(?:[ ().-]{0,2}\d){7,14}(?![\w])")


def utc_now() -> str:
    return datetime.now(UTC).isoformat()


# ------------------------------------------------------------------ execution ledger


def insert_ledger_step(
    conn: sqlite3.Connection,
    *,
    tenant_id: str,
    idempotency_key: str,
    step_index: int,
    payload_hash: str,
    correlation_id: str,
    status: str = "PENDING",
) -> bool:
    """Record a step. Returns ``False`` when the identical step already exists (idempotent).

    Raises ``IdempotencyPayloadMismatchError`` when the key exists with another payload hash
    (EC-04-01, payload substitution).
    """
    row = conn.execute(
        "SELECT payload_hash FROM execution_ledger "
        "WHERE tenant_id = ? AND idempotency_key = ? AND step_index = ?",
        (tenant_id, idempotency_key, step_index),
    ).fetchone()
    if row is not None:
        if row[0] != payload_hash:
            raise IdempotencyPayloadMismatchError(
                f"ledger step ({tenant_id}, {idempotency_key}, {step_index}) exists with "
                "a different payload hash"
            )
        return False
    now = utc_now()
    conn.execute(
        "INSERT INTO execution_ledger (tenant_id, idempotency_key, step_index, payload_hash, "
        "correlation_id, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (tenant_id, idempotency_key, step_index, payload_hash, correlation_id, status, now, now),
    )
    return True


def update_ledger_status(
    conn: sqlite3.Connection,
    *,
    tenant_id: str,
    idempotency_key: str,
    step_index: int,
    status: str,
    external_result_ref: str | None = None,
) -> None:
    conn.execute(
        "UPDATE execution_ledger SET status = ?, external_result_ref = COALESCE(?, "
        "external_result_ref), attempts = attempts + 1, updated_at = ? "
        "WHERE tenant_id = ? AND idempotency_key = ? AND step_index = ?",
        (status, external_result_ref, utc_now(), tenant_id, idempotency_key, step_index),
    )


def get_ledger_step(
    conn: sqlite3.Connection, tenant_id: str, idempotency_key: str, step_index: int
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM execution_ledger "
        "WHERE tenant_id = ? AND idempotency_key = ? AND step_index = ?",
        (tenant_id, idempotency_key, step_index),
    ).fetchone()
    return dict(row) if row is not None else None


@dataclass(frozen=True)
class LeaseClaim:
    """A worker's claim on ledger step ``(tenant_id, idempotency_key, step_index)``."""

    step: tuple[str, str, int]
    payload_hash: str
    correlation_id: str
    lease_owner: str
    lease_expires_at: str  # ISO-8601 UTC


def claim_lease(conn: sqlite3.Connection, claim: LeaseClaim) -> tuple[dict[str, Any], bool]:
    """Atomically take the lease of a ledger step (T-12).

    A missing step is inserted as PENDING and a FAILED step (nothing was written, a retry is
    safe) is moved back to PENDING with the new payload hash; both return ``(row, True)``. Any
    other existing step is returned unchanged as ``(row, False)``: the caller decides (cached
    result, in progress, reconcile, mismatch). Runs in one ``BEGIN IMMEDIATE`` transaction
    unless the caller already holds one.
    """
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        result = _claim(conn, claim)
    except BaseException:
        if own:
            conn.execute("ROLLBACK")
        raise
    if own:
        conn.execute("COMMIT")
    return result


def _claim(conn: sqlite3.Connection, claim: LeaseClaim) -> tuple[dict[str, Any], bool]:
    row = get_ledger_step(conn, *claim.step)
    now = utc_now()
    lease = (claim.lease_owner, claim.lease_expires_at)
    if row is None:
        conn.execute(
            "INSERT INTO execution_ledger (tenant_id, idempotency_key, step_index, payload_hash, "
            "correlation_id, status, lease_owner, lease_expires_at, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, 'PENDING', ?, ?, ?, ?)",
            (*claim.step, claim.payload_hash, claim.correlation_id, *lease, now, now),
        )
    elif row["status"] == "FAILED":
        conn.execute(
            # The stored correlation_id is kept (FR-12-04): a retry is looked up and posted
            # under the same id, so a write of the earlier attempt that did land is found.
            "UPDATE execution_ledger SET status = 'PENDING', payload_hash = ?, "
            "lease_owner = ?, lease_expires_at = ?, reconcile_deadline_at = NULL, updated_at = ? "
            "WHERE tenant_id = ? AND idempotency_key = ? AND step_index = ?",
            (claim.payload_hash, *lease, now, *claim.step),
        )
    else:
        return row, False
    claimed = get_ledger_step(conn, *claim.step)
    assert claimed is not None
    return claimed, True


def list_reconcilable(conn: sqlite3.Connection, now: str) -> list[dict[str, Any]]:
    """PENDING steps whose lease expired before ``now`` (ISO-8601 UTC, same format as the
    stored ``lease_expires_at``): their worker died, the outcome of their write is unknown."""
    rows = conn.execute(
        "SELECT * FROM execution_ledger WHERE status = 'PENDING' "
        "AND lease_expires_at IS NOT NULL AND lease_expires_at < ? "
        "ORDER BY tenant_id, idempotency_key, step_index",
        (now,),
    ).fetchall()
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ knowledge


def upsert_knowledge_chunk(
    conn: sqlite3.Connection, tenant_id: str, chunk: Mapping[str, Any]
) -> None:
    """Insert or replace one knowledge chunk; the CHECK constraints reject ``closed_ticket``."""
    fields = (
        "chunk_id",
        "source_type",
        "visibility",
        "acl_scope",
        "status",
        "effective_from",
        "effective_to",
        "product_version",
        "language",
        "approved_by",
        "source_updated_at",
        "title",
        "body",
        "subject_ref",
    )
    values = [chunk.get(f) for f in fields]
    source_hash = hashlib.sha256(f"{chunk['title']}\n{chunk['body']}".encode()).hexdigest()
    conn.execute(
        f"INSERT INTO knowledge_chunks (tenant_id, {', '.join(fields)}, source_hash) "  # noqa: S608
        f"VALUES (?, {', '.join('?' for _ in fields)}, ?) "
        "ON CONFLICT (tenant_id, chunk_id) DO UPDATE SET "
        + ", ".join(f"{f} = excluded.{f}" for f in (*fields[1:], "source_hash")),
        (tenant_id, *values, source_hash),
    )


def search_knowledge(
    conn: sqlite3.Connection, tenant_id: str, query: str, acl_scopes: list[str], limit: int = 5
) -> list[dict[str, Any]]:
    """FTS5 search over active, visible chunks (ACL pre-filter before ranking)."""
    placeholders = ", ".join("?" for _ in acl_scopes) or "NULL"
    rows = conn.execute(
        "SELECT k.chunk_id, k.title, k.source_type, k.acl_scope FROM knowledge_fts f "  # noqa: S608
        "JOIN knowledge_chunks k ON k.id = f.rowid "
        "WHERE knowledge_fts MATCH ? AND k.tenant_id = ? AND k.status = 'active' "
        f"AND (k.visibility = 'public' OR k.acl_scope IN ({placeholders})) "
        "ORDER BY bm25(knowledge_fts) LIMIT ?",
        (_fts_query(query), tenant_id, *acl_scopes, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def _fts_query(text: str) -> str:
    """Quote every word, so user text can never use FTS5 query syntax."""
    words = re.findall(r"\w+", text)
    return " OR ".join('"' + w.replace('"', "") + '"' for w in words) or '""'


# ------------------------------------------------------------------ workflow runs


def insert_workflow_run(conn: sqlite3.Connection, run: Mapping[str, Any]) -> None:
    fields = (
        "run_id",
        "tenant_id",
        "trigger_event_id",
        "parent_run_id",
        "ticket_id",
        "fsm_state",
        "autonomy_phase",
        "estimated_cost_usd",
        "currency",
        "pricing_version",
        "error_code",
        "retry_count",
        "degraded_mode",
        "started_at",
        "finished_at",
    )
    defaults: dict[str, Any] = {"retry_count": 0, "degraded_mode": 0, "started_at": utc_now()}
    values = [run.get(f, defaults.get(f)) for f in fields]
    conn.execute(
        f"INSERT INTO workflow_runs ({', '.join(fields)}) "  # noqa: S608
        f"VALUES ({', '.join('?' for _ in fields)})",
        values,
    )


def get_workflow_run(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM workflow_runs WHERE run_id = ?", (run_id,)).fetchone()
    return dict(row) if row is not None else None


# ------------------------------------------------------------------ audit trail (hash chain)


def _entry_hash(
    prev_hash: str,
    tenant_id: str,
    run_id: str | None,
    decision_type: str,
    decision_json: str,
    created_at: str,
) -> str:
    material = json.dumps(
        [prev_hash, tenant_id, run_id, decision_type, decision_json, created_at],
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def append_decision(
    conn: sqlite3.Connection,
    *,
    tenant_id: str,
    decision_type: str,
    decision: Mapping[str, Any],
    run_id: str | None = None,
) -> str:
    """Append one decision to the tenant's hash chain; returns its ``entry_hash``.

    The trail stores no raw PII (ADR-010). Callers pass references only; as a last line of
    defence, values that look like e-mail addresses or phone numbers are refused.
    The head is read and the entry inserted in one ``BEGIN IMMEDIATE`` transaction (unless the
    caller already holds one), and ``UNIQUE (tenant_id, prev_hash)`` rejects a forked chain.
    """
    decision_json = json.dumps(decision, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if _EMAIL_RE.search(decision_json) or _PHONE_RE.search(decision_json):
        raise PersonalDataInAuditError("decision contains contact data; store a reference")
    own = not conn.in_transaction
    if own:
        conn.execute("BEGIN IMMEDIATE")
    try:
        entry_hash = _append(conn, tenant_id, decision_type, decision_json, run_id)
    except BaseException:
        if own:
            conn.execute("ROLLBACK")
        raise
    if own:
        conn.execute("COMMIT")
    return entry_hash


def _append(
    conn: sqlite3.Connection,
    tenant_id: str,
    decision_type: str,
    decision_json: str,
    run_id: str | None,
) -> str:
    row = conn.execute(
        "SELECT entry_hash FROM audit_trail_decisions WHERE tenant_id = ? "
        "ORDER BY seq DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()
    prev_hash = row[0] if row is not None else GENESIS_HASH
    created_at = utc_now()
    entry_hash = _entry_hash(prev_hash, tenant_id, run_id, decision_type, decision_json, created_at)
    conn.execute(
        "INSERT INTO audit_trail_decisions (tenant_id, run_id, decision_type, decision_json, "
        "created_at, prev_hash, entry_hash) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (tenant_id, run_id, decision_type, decision_json, created_at, prev_hash, entry_hash),
    )
    return entry_hash


def chain_head(conn: sqlite3.Connection, tenant_id: str) -> tuple[str, int]:
    """``(entry_hash of the newest entry, number of entries)``; store it outside the database
    (ledger export, backup, monitoring) to detect truncation later."""
    row = conn.execute(
        "SELECT entry_hash FROM audit_trail_decisions WHERE tenant_id = ? ORDER BY seq DESC "
        "LIMIT 1",
        (tenant_id,),
    ).fetchone()
    count = conn.execute(
        "SELECT COUNT(*) FROM audit_trail_decisions WHERE tenant_id = ?", (tenant_id,)
    ).fetchone()[0]
    return (row[0] if row else GENESIS_HASH), int(count)


def verify_hash_chain(
    conn: sqlite3.Connection,
    tenant_id: str,
    expected_head: str | None = None,
    expected_count: int | None = None,
) -> bool:
    """Recompute the tenant's chain; ``False`` on any edited, removed or reordered entry.

    The chain alone cannot see removal of the newest entries (or of all of them): pass an anchor
    saved earlier from :func:`chain_head`. ``expected_head`` is the anchor that matters: the head
    may have moved on since, but it must still be part of the chain. ``expected_count`` is only an
    extra check (a cut tail followed by the same number of new entries passes it).
    """
    walk = _walk_chain(conn, tenant_id)
    if walk.broken_seq is not None:
        return False
    if expected_count is not None and walk.count < expected_count:
        return False
    return expected_head is None or expected_head in walk.seen


@dataclass(frozen=True)
class _ChainWalk:
    count: int
    broken_seq: int | None
    seen: frozenset[str]


def first_chain_break(conn: sqlite3.Connection, tenant_id: str) -> int | None:
    """``seq`` of the first entry whose link or hash does not verify; ``None`` for an intact
    chain (T-12 FR-12-08: report where the chain breaks, not only that it does)."""
    return _walk_chain(conn, tenant_id).broken_seq


def _walk_chain(conn: sqlite3.Connection, tenant_id: str) -> _ChainWalk:
    prev_hash = GENESIS_HASH
    seen = {GENESIS_HASH}
    rows = conn.execute(
        "SELECT seq, run_id, decision_type, decision_json, created_at, prev_hash, entry_hash "
        "FROM audit_trail_decisions WHERE tenant_id = ? ORDER BY seq",
        (tenant_id,),
    ).fetchall()
    for seq, run_id, decision_type, decision_json, created_at, stored_prev, stored_hash in rows:
        expected = _entry_hash(
            prev_hash, tenant_id, run_id, decision_type, decision_json, created_at
        )
        if stored_prev != prev_hash or expected != stored_hash:
            return _ChainWalk(len(rows), int(seq), frozenset(seen))
        prev_hash = stored_hash
        seen.add(stored_hash)
    return _ChainWalk(len(rows), None, frozenset(seen))
