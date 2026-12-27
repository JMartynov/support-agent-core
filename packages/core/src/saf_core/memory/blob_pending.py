"""Durable list of blob files due for deletion (T-15 FR-15-04, ADR-010).

The rows that reference blobs are deleted in one transaction; the names of their blob files are
written to ``saf_blob_pending`` in that same transaction. Files are removed after the commit, and
a name leaves the table only once its file is gone (or a live row references it again). So no
failure after the commit — a locked file, an unreadable database, a crash — can lose a name: every
later clean-up of that blob directory retries it. Each name passes a reference check right before
its file is removed; when the check cannot run nothing is removed and everything is retried later.
The table holds the tenant id, the blob directory and file names only (no personal data). The
tenant is the one whose rows referenced the name: a file may be retried by any clean-up of its
directory, but failures are reported only to the tenant that queued them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection

from saf_storage_sqlite import Database

from .blobs import BlobDeletion, BlobStore, blob_key
from .clock import opened, write_transaction

TABLE = "saf_blob_pending"
_DDL = (
    f"CREATE TABLE IF NOT EXISTS {TABLE} ("
    "tenant_id TEXT NOT NULL, blob_root TEXT NOT NULL, ref TEXT NOT NULL, "
    "PRIMARY KEY (tenant_id, blob_root, ref))"
)
_OUTCOMES = ("deleted", "missing", "refused", "failed", "kept")


def add_pending(
    conn: sqlite3.Connection, tenant_id: str, store: BlobStore, refs: Collection[str]
) -> None:
    """Record the tenant's names due for deletion (inside the caller's transaction)."""
    if not refs:
        return
    conn.execute(_DDL)
    conn.executemany(
        f"INSERT OR IGNORE INTO {TABLE} (tenant_id, blob_root, ref) VALUES (?, ?, ?)",  # noqa: S608
        [(tenant_id, str(store.root), r) for r in refs],
    )


def _exists(conn: sqlite3.Connection) -> bool:
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (TABLE,)
    ).fetchone()
    return found is not None


def _pending(conn: sqlite3.Connection, store: BlobStore) -> dict[str, set[str]]:
    """Pending names of ``store`` -> the tenants that queued them."""
    if not _exists(conn):
        return {}
    rows = conn.execute(
        f"SELECT ref, tenant_id FROM {TABLE} WHERE blob_root = ?",  # noqa: S608
        (str(store.root),),
    ).fetchall()
    pending: dict[str, set[str]] = {}
    for ref, tenant in rows:
        pending.setdefault(str(ref), set()).add(str(tenant))
    return pending


def _live(conn: sqlite3.Connection, refs: set[str]) -> set[str]:
    where = "lower(rtrim(blob_ref, '. ')) = ?"
    return {
        r
        for r in refs
        for table in ("message_dag", "case_summaries")
        if conn.execute(
            f"SELECT 1 FROM {table} WHERE blob_ref IS NOT NULL AND {where} LIMIT 1",  # noqa: S608
            (blob_key(r),),
        ).fetchone()
    }


def pending_count(db: Database, store: BlobStore) -> int:
    """Pending names of ``store`` (all tenants)."""
    with opened(db) as conn:
        return len(_pending(conn, store))


def queued_elsewhere(db: Database, tenant_id: str, store: BlobStore | None) -> int | None:
    """The tenant's names still queued under another blob directory than ``store`` (all of the
    tenant's, without a store); ``None`` when the list cannot be read. Such names are retried
    only by a clean-up of their own directory, so a report shows them instead of claiming the
    run complete. Other tenants' names are not this run's concern."""
    try:
        with opened(db) as conn:
            if not _exists(conn):
                return 0
            root = str(store.root) if store is not None else None
            row = conn.execute(
                f"SELECT COUNT(*) FROM {TABLE} WHERE tenant_id = ? "  # noqa: S608
                "AND (? IS NULL OR blob_root != ?)",
                (tenant_id, root, root),
            ).fetchone()
    except sqlite3.Error:
        return None
    return int(row[0])


def clean_blobs(
    db: Database, store: BlobStore, requested: Collection[str] = (), tenant_id: str | None = None
) -> BlobDeletion:
    """Remove the files of every pending name of ``store`` that no row references; counts are for
    ``requested`` (``failed`` also counts earlier names of ``tenant_id`` — of any tenant without
    one — that failed again; another tenant's locked file is retried but not reported here)."""
    wanted = set(requested)
    try:
        with opened(db) as conn:
            pending = _pending(conn, store)
            live = _live(conn, set(pending))
    except sqlite3.Error:  # the list or the references cannot be read: remove nothing now
        return BlobDeletion(failed=len(wanted))
    counts = dict.fromkeys(_OUTCOMES, 0)
    done: list[str] = []
    for ref in sorted(pending):
        result = "kept" if ref in live else store.remove(ref)
        if result != "failed":
            done.append(ref)
        if ref in wanted:
            counts[result] += 1
    mine = [r for r, owners in pending.items() if tenant_id is None or tenant_id in owners]
    counts["failed"] = len(set(mine) - set(done))
    _forget(db, store, done)
    return BlobDeletion(**counts)


def _forget(db: Database, store: BlobStore, refs: list[str]) -> None:
    """Drop handled names; if that fails they stay and are found ``missing`` next time."""
    try:
        with opened(db) as conn, write_transaction(conn):
            conn.executemany(
                f"DELETE FROM {TABLE} WHERE blob_root = ? AND ref = ?",  # noqa: S608
                [(str(store.root), r) for r in refs],
            )
    except sqlite3.Error:
        return
