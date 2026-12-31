"""TTL purge and GDPR subject erasure (ADR-010).

- ``purge_expired`` deletes ``message_dag`` and ``case_summaries`` rows with
  ``expires_at <= now`` and hands the blob references of those rows to a clean-up hook.
- ``erase_subject_rows`` deletes, in one transaction, everything stored about one data subject
  through ``saf_storage_sqlite.delete_subject_data`` (``message_dag``, ``case_summaries``,
  ``customer_facts``, personal ``knowledge_chunks`` and, through its triggers, their
  ``knowledge_fts`` entries) plus the feedback events linked to the subject. After the commit the
  FTS index is optimised (FTS5 deletes only tombstone terms; ``optimize`` rewrites the index
  without them) and the WAL is checkpointed; the connection uses ``secure_delete``, so freed pages
  are overwritten. A failure after the commit is reported in ``ErasedRows.errors`` and never
  stops the clean-up, cache eviction and audit that follow. ``audit_trail_decisions`` is never
  touched.

A blob still referenced by a remaining row (of any tenant, compared with ``blob_key``) is kept.
When rows to delete reference blobs but no blob store or hook is given, nothing is deleted
(``BlobDirectoryRequiredError``): the files, with the personal data in them, would be orphaned.
Reports hold counts only (Zero-PII); the subject reference is not written to the audit trail.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from saf_storage_sqlite import Database, delete_subject_data

from ..dedup.engine import person_mark
from .blob_pending import add_pending
from .blobs import BlobDeletion, BlobStore, blob_key
from .clock import checkpoint, iso, opened, write_transaction
from .errors import BlobDirectoryRequiredError
from .subject_links import (
    erase_feedback,
    exports_of_subject,
    linked_feedback,
    queue_candidates,
)

BlobCleanupHook = Callable[[Sequence[str]], None]

#: Tables ``delete_subject_data`` erases, in report order.
SUBJECT_TABLES = ("message_dag", "case_summaries", "customer_facts", "knowledge_chunks")
#: The marks that find duplicates hold no text, but each belongs to one person's ticket.
_OF_PERSON = "tenant_id = ? AND substr(bucket, 1, ?) = ?"
#: They compare tickets of a few hours. After this time they serve nothing [proposed].
MARKS_KEPT = timedelta(days=30)
_BLOB_TABLES = ("message_dag", "case_summaries")
_EXPIRED = "expires_at IS NOT NULL AND julianday(expires_at) <= julianday(?)"


@dataclass(frozen=True)
class PurgeReport:
    messages: int
    summaries: int
    blob_refs: int
    blobs: BlobDeletion | None = None
    recorded: tuple[str, ...] = ()  # names recorded as pending (with a blob store)
    errors: tuple[str, ...] = ()  # labels of failures after the commit
    marks: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "message_dag": self.messages,
            "case_summaries": self.summaries,
            "ticket_shadow": self.marks,
            "blob_refs": self.blob_refs,
            "blob_files": self.blobs.as_dict() if self.blobs else None,
            "errors": list(self.errors),
        }


@dataclass(frozen=True)
class SubjectDeletionReport:
    dry_run: bool
    counts: Mapping[str, int]
    blob_refs: int
    blobs: BlobDeletion | None = None
    caches_evicted: int = 0
    audit_entry_hash: str | None = None
    staging_lines: int = 0
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors and (self.blobs is None or self.blobs.ok)

    def as_dict(self) -> dict[str, object]:
        return {
            "dry_run": self.dry_run,
            "counts": dict(self.counts),
            "blob_refs": self.blob_refs,
            "blob_files": self.blobs.as_dict() if self.blobs else None,
            "staging_lines": self.staging_lines,
            "caches_evicted": self.caches_evicted,
            "audit_entry_hash": self.audit_entry_hash,
            "errors": list(self.errors),
        }

    def audit_labels(self) -> list[str]:
        """``message_dag:3``-style labels for the audit record (counts only)."""
        blobs = self.blobs or BlobDeletion()
        return [
            *(f"{t}:{n}" for t, n in self.counts.items()),
            f"blob_files:{blobs.deleted}",
            f"blob_files_failed:{blobs.failed}",
            f"blob_refs_refused:{blobs.refused}",
            f"staging_lines:{self.staging_lines}",
            *(f"error:{e}" for e in self.errors),
        ]


@dataclass(frozen=True)
class ErasedRows:
    """What ``erase_subject_rows`` committed and what is left to clean up outside SQLite."""

    counts: Mapping[str, int]
    blob_refs: int
    orphaned_blobs: list[str] = field(default_factory=list)
    staging_candidates: set[str] = field(default_factory=set)
    staging_files: tuple[Path, ...] = ()  # files the subject's candidates were exported to
    errors: tuple[str, ...] = ()


def _blob_refs(conn: sqlite3.Connection, where: str, params: Sequence[object]) -> set[str]:
    return {
        str(row[0])
        for table in _BLOB_TABLES
        for row in conn.execute(
            f"SELECT blob_ref FROM {table} WHERE blob_ref IS NOT NULL AND {where}",  # noqa: S608
            tuple(params),
        )
    }


def unreferenced(conn: sqlite3.Connection, refs: set[str]) -> list[str]:
    """The refs no remaining row of any tenant points to (safe to delete as files). Compared
    case-insensitively and without trailing dots/spaces, as the file system resolves names."""
    where = "lower(rtrim(blob_ref, '. ')) = ?"
    return sorted(r for r in refs if not _blob_refs(conn, where, (blob_key(r),)))


def _require_cleanup(refs: set[str], cleanup: object | None) -> None:
    if refs and cleanup is None:
        raise BlobDirectoryRequiredError(
            f"{len(refs)} blob reference(s) to delete but no blob store was given"
        )


def _delete_expired(conn: sqlite3.Connection, tenant_id: str, at: str) -> list[int]:
    return [
        conn.execute(
            f"DELETE FROM {table} WHERE tenant_id = ? AND {_EXPIRED}",  # noqa: S608
            (tenant_id, at),
        ).rowcount
        for table in _BLOB_TABLES
    ]


def _delete_old_marks(conn: sqlite3.Connection, tenant_id: str, end: datetime) -> int:
    """By the creation of the ticket. One without a readable time goes too."""
    old = "COALESCE(julianday(external_updated_at) <= julianday(?), 1)"
    where = f"tenant_id = ? AND {old}"
    values = (tenant_id, iso(end))
    return conn.execute(f"DELETE FROM ticket_shadow WHERE {where}", values).rowcount  # noqa: S608


def _person(tenant_id: str, subject_ref: str) -> tuple[str, int, str]:
    mark = person_mark(subject_ref)
    return tenant_id, len(mark), mark


def purge_expired(
    db: Database,
    tenant_id: str,
    now: datetime,
    cleanup: BlobCleanupHook | BlobStore | None = None,
    marks_kept: timedelta = MARKS_KEPT,
) -> PurgeReport:
    """Delete the tenant's expired working and episodic memory. With a ``BlobStore``
    the blob names are recorded as pending in the same transaction (``clean_blobs`` removes
    them); a hook gets the unreferenced names after the commit."""
    at = iso(now)
    store = cleanup if isinstance(cleanup, BlobStore) else None
    with opened(db) as conn:
        with write_transaction(conn):
            refs = _blob_refs(conn, f"tenant_id = ? AND {_EXPIRED}", (tenant_id, at))
            _require_cleanup(refs, cleanup)
            if store is not None:
                add_pending(conn, tenant_id, store, refs)
            counts = _delete_expired(conn, tenant_id, at)
            marks = _delete_old_marks(conn, tenant_id, now - marks_kept)
        orphaned, errors = _orphaned_after_commit(conn, refs)
    if store is not None:
        recorded = tuple(sorted(refs))
        report = PurgeReport(counts[0], counts[1], len(orphaned), recorded=recorded, errors=errors)
        return replace(report, marks=marks)
    if orphaned and callable(cleanup):
        cleanup(orphaned)  # after the commit: a failed hook never resurrects rows
    return PurgeReport(counts[0], counts[1], len(orphaned), errors=errors, marks=marks)


def _orphaned_after_commit(
    conn: sqlite3.Connection, refs: set[str]
) -> tuple[list[str], tuple[str, ...]]:
    """The unreferenced names, read after the commit. A failed read is reported
    (``post_commit_read_failed``), never raised: the rows are gone. With a blob store the names
    are already recorded and retried; a hook is then not called (it could delete a file that is
    still referenced)."""
    try:
        return unreferenced(conn, refs), ()
    except sqlite3.Error:
        return [], ("post_commit_read_failed",)


def count_subject(conn: sqlite3.Connection, tenant_id: str, subject_ref: str) -> dict[str, int]:
    counts = {
        table: int(
            conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE tenant_id = ? AND subject_ref = ?",  # noqa: S608
                (tenant_id, subject_ref),
            ).fetchone()[0]
        )
        for table in SUBJECT_TABLES
    }
    counts["feedback_events"] = len(linked_feedback(conn, tenant_id, subject_ref))
    marks = f"SELECT COUNT(*) FROM ticket_shadow WHERE {_OF_PERSON}"  # noqa: S608
    counts["ticket_shadow"] = int(
        conn.execute(marks, _person(tenant_id, subject_ref)).fetchone()[0]
    )
    return counts


def _subject_refs(conn: sqlite3.Connection, tenant_id: str, subject_ref: str) -> set[str]:
    return _blob_refs(conn, "tenant_id = ? AND subject_ref = ?", (tenant_id, subject_ref))


def dry_run_subject(db: Database, tenant_id: str, subject_ref: str) -> SubjectDeletionReport:
    with opened(db) as conn:
        counts = count_subject(conn, tenant_id, subject_ref)
        refs = _subject_refs(conn, tenant_id, subject_ref)
    return SubjectDeletionReport(True, counts, len(refs))


def scrub_fts(conn: sqlite3.Connection) -> None:
    """Rewrite the FTS index without tombstoned terms and checkpoint the WAL (best effort)."""
    with write_transaction(conn):
        conn.execute("INSERT INTO knowledge_fts (knowledge_fts) VALUES ('optimize')")
    checkpoint(conn)


def _after_commit(conn: sqlite3.Connection) -> tuple[str, ...]:
    try:
        scrub_fts(conn)
    except sqlite3.Error:
        return ("fts_scrub_failed",)
    return ()


def erase_subject_rows(
    db: Database, tenant_id: str, subject_ref: str, *, blob_store: BlobStore | None
) -> ErasedRows:
    """Erase the subject's rows in one transaction; return what is left for clean-up. Every blob
    ref of the erased rows is recorded as pending in that transaction (``clean_blobs`` keeps
    those still referenced)."""
    with opened(db) as conn:
        conn.execute("PRAGMA secure_delete = ON")
        with write_transaction(conn):
            counts = count_subject(conn, tenant_id, subject_ref)
            refs = _subject_refs(conn, tenant_id, subject_ref)
            _require_cleanup(refs, blob_store)
            if blob_store is not None:
                add_pending(conn, tenant_id, blob_store, refs)
            feedback = linked_feedback(conn, tenant_id, subject_ref)
            exported, staging_files = exports_of_subject(conn, tenant_id, subject_ref)
            candidates = queue_candidates(conn, tenant_id, subject_ref) | exported
            delete_subject_data(conn, tenant_id, subject_ref)  # caller's transaction
            erase_feedback(conn, tenant_id, feedback)
            conn.execute(
                f"DELETE FROM ticket_shadow WHERE {_OF_PERSON}",  # noqa: S608
                _person(tenant_id, subject_ref),
            )
        errors = _after_commit(conn)
    return ErasedRows(counts, len(refs), sorted(refs), candidates, staging_files, errors)
