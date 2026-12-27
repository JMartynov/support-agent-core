"""Cascading erasure of one data subject (T-04 FR-04-07, AC-04-04)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable


def delete_subject_data(
    conn: sqlite3.Connection,
    tenant_id: str,
    subject_ref: str,
    on_blob_refs: Callable[[list[str]], None] | None = None,
) -> list[str]:
    """Delete everything stored about ``subject_ref`` in one transaction.

    Removes rows from ``message_dag``, ``case_summaries``, ``customer_facts`` and personal
    ``knowledge_chunks`` (the FTS index follows through triggers). The immutable
    ``audit_trail_decisions`` is not touched: it holds no raw PII (ADR-010).
    Returns the blob references to delete in the out-of-band blob store. ``on_blob_refs`` is
    called after the commit, and only when this function owns the transaction; when the caller
    already holds one, the caller deletes the blobs after its own commit.
    """
    own_transaction = not conn.in_transaction
    if own_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        blob_refs = [
            row[0]
            for table in ("message_dag", "case_summaries")
            for row in conn.execute(
                f"SELECT blob_ref FROM {table} "  # noqa: S608 - fixed table names
                "WHERE tenant_id = ? AND subject_ref = ? AND blob_ref IS NOT NULL",
                (tenant_id, subject_ref),
            )
        ]
        for table in ("message_dag", "case_summaries", "customer_facts", "knowledge_chunks"):
            conn.execute(
                f"DELETE FROM {table} WHERE tenant_id = ? AND subject_ref = ?",  # noqa: S608
                (tenant_id, subject_ref),
            )
    except BaseException:
        if own_transaction:
            conn.execute("ROLLBACK")
        raise
    if own_transaction:
        conn.execute("COMMIT")
    refs = sorted(set(blob_refs))
    if own_transaction and on_blob_refs is not None and refs:
        on_blob_refs(refs)
    return refs
