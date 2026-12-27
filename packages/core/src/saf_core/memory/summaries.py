"""Episodic memory: ``case_summaries`` (T-15 FR-15-03, ADR-009, ADR-010).

A summary is stored only after ``strip_pii`` and the stored-injection guard. Its trust label is in
the column ``taint`` (H-02); a row that names none is ``UNTRUSTED_EXTERNAL``. Expiry slides:
rewriting or ``touch``-ing a summary renews ``expires_at``; expired rows are never served.
``created_at`` is the time of the text, so a rewrite changes it too.

A rewrite (same ``summary_id``) cannot move the summary to another data subject
(``SubjectChangeError``); a blob the rewrite replaces is recorded in the durable blob retry list
(``saf_blob_pending``) inside the rewrite's own transaction, and removed after the commit when no
other row references it — a crash or a lock after the commit leaves the name queued, never lost.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection
from dataclasses import dataclass
from datetime import timedelta

from saf_storage_sqlite import Database

from ..guardrails.pii_strip import strip_pii
from .blob_pending import add_pending, clean_blobs
from .blobs import BlobStore, check_blob_ref
from .clock import Clock, checkpoint, iso, opened, write_transaction
from .errors import BlobDirectoryRequiredError, ErasedMeanwhileError, SubjectChangeError
from .trust import TaintedText, TrustLevel, guard_memory_write, merge_taint

_MAX_SUMMARY_CHARS = 4000
#: Type of the audit record that ends an erasure.
ERASURE_RECORD = "gdpr_delete_subject"
_COLUMNS = "summary_id, subject_ref, ticket_id, summary, taint, created_at, expires_at"
_LIVE = "(expires_at IS NULL OR julianday(expires_at) > julianday(?))"


@dataclass(frozen=True)
class CaseSummary:
    summary_id: str
    subject_ref: str
    session_id: str | None
    summary: TaintedText
    redaction_kinds: tuple[str, ...]
    created_at: str
    expires_at: str | None


@dataclass(frozen=True)
class NewSummary:
    subject_ref: str
    summary_id: str
    summary: TaintedText
    session_id: str | None = None
    blob_ref: str | None = None


class CaseSummaries:
    def __init__(self, db: Database, clock: Clock, ttl: timedelta) -> None:
        self._db = db
        self._clock = clock
        self._ttl = ttl

    def write(
        self,
        tenant_id: str,
        new: NewSummary,
        blob_store: BlobStore | None = None,
        *,
        audit_seq: int | None = None,
    ) -> CaseSummary:
        """``audit_seq``: the end of the audit trail before the text was made. An erasure of the
        tenant since then refuses the write (``ErasedMeanwhileError``)."""
        if not new.summary_id or len(new.summary_id) > 128:
            raise ValueError("summary_id must be 1-128 characters")
        check_blob_ref(new.blob_ref)
        guard_memory_write(new.summary.text, field="case_summaries.summary")
        redaction = strip_pii(new.summary.text)  # mask first: a cut must not split a secret
        now = self._clock()
        created, expires = iso(now), iso(now + self._ttl)
        with opened(self._db) as conn, write_transaction(conn):
            if audit_seq is not None and _is_erased_since(conn, tenant_id, audit_seq):
                raise ErasedMeanwhileError("a person was erased since the text was made")
            replaced = _replaced_blob(conn, tenant_id, new, blob_store)
            taint = merge_taint(new.summary.taint, *_old_taint(conn, tenant_id, new.summary_id))
            masked = TaintedText(redaction.text[:_MAX_SUMMARY_CHARS], taint)
            if blob_store is not None:
                add_pending(conn, tenant_id, blob_store, replaced)
            _upsert(
                conn,
                (
                    tenant_id,
                    new.summary_id,
                    new.subject_ref,
                    new.session_id,
                    masked.text,
                    masked.taint.name,
                    new.blob_ref,
                    created,
                    expires,
                ),
            )
        if replaced and blob_store is not None:
            clean_blobs(self._db, blob_store, sorted(replaced), tenant_id)
        return CaseSummary(
            new.summary_id,
            new.subject_ref,
            new.session_id,
            masked,
            redaction.kinds,
            created,
            expires,
        )

    def get(self, tenant_id: str, summary_id: str) -> CaseSummary | None:
        with opened(self._db) as conn:
            row = conn.execute(
                f"SELECT {_COLUMNS} FROM case_summaries "  # noqa: S608 - fixed text
                f"WHERE tenant_id = ? AND summary_id = ? AND {_LIVE}",
                (tenant_id, summary_id, iso(self._clock())),
            ).fetchone()
        return _summary(row) if row is not None else None

    def delete(self, tenant_id: str, summary_id: str) -> None:
        """Only for a summary without a blob: its file would stay."""
        with opened(self._db) as conn, write_transaction(conn):
            conn.execute(
                "DELETE FROM case_summaries WHERE tenant_id = ? AND summary_id = ? "
                "AND blob_ref IS NULL",
                (tenant_id, summary_id),
            )

    def people_of(self, tenant_id: str, ticket_id: str) -> frozenset[str]:
        """Whose summaries there are for the ticket, also expired ones."""
        with opened(self._db) as conn:
            rows = conn.execute(
                "SELECT DISTINCT subject_ref FROM case_summaries "
                "WHERE tenant_id = ? AND ticket_id = ?",
                (tenant_id, ticket_id),
            ).fetchall()
        return frozenset(str(row[0]) for row in rows)

    def audit_seq(self) -> int:
        """The end of the audit trail, for ``write``."""
        with opened(self._db) as conn:
            row = conn.execute("SELECT MAX(seq) FROM audit_trail_decisions").fetchone()
        return int(row[0] or 0)

    def delete_expired(self, tenant_id: str) -> None:
        """Without those that have a blob: ``purge_expired`` with a blob store deletes them."""
        with opened(self._db) as conn, write_transaction(conn):
            conn.execute(
                f"DELETE FROM case_summaries WHERE tenant_id = ? AND NOT {_LIVE} "  # noqa: S608
                "AND blob_ref IS NULL",
                (tenant_id, iso(self._clock())),
            )

    def delete_of(self, tenant_id: str, subject_ref: str) -> None:
        """What was written while the person was being erased."""
        with opened(self._db) as conn:
            with write_transaction(conn):
                deleted = conn.execute(
                    "DELETE FROM case_summaries WHERE tenant_id = ? AND subject_ref = ? "
                    "AND blob_ref IS NULL",
                    (tenant_id, subject_ref),
                ).rowcount
            if deleted:  # the text must not stay in the write-ahead log
                checkpoint(conn)

    def for_tickets(
        self, tenant_id: str, subject_ref: str, ticket_ids: Collection[str]
    ) -> list[CaseSummary]:
        """The person's live summaries of these tickets only, the newest first."""
        with opened(self._db) as conn:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM case_summaries "  # noqa: S608 - fixed text
                "WHERE tenant_id = ? AND subject_ref = ? "
                f"AND ticket_id IN (SELECT value FROM json_each(?)) AND {_LIVE} "
                "ORDER BY julianday(created_at) DESC, summary_id",
                (tenant_id, subject_ref, json.dumps(sorted(ticket_ids)), iso(self._clock())),
            ).fetchall()
        return [_summary(row) for row in rows]

    def touch(self, tenant_id: str, summary_id: str) -> bool:
        """Slide the expiry of a live summary; ``False`` when there is none."""
        now = self._clock()
        with opened(self._db) as conn, write_transaction(conn):
            cursor = conn.execute(
                "UPDATE case_summaries SET expires_at = ? WHERE tenant_id = ? AND summary_id = ? "  # noqa: S608
                f"AND {_LIVE}",
                (iso(now + self._ttl), tenant_id, summary_id, iso(now)),
            )
        return cursor.rowcount > 0


def _summary(row: sqlite3.Row) -> CaseSummary:
    return CaseSummary(
        summary_id=row["summary_id"],
        subject_ref=row["subject_ref"],
        session_id=row["ticket_id"],
        summary=TaintedText(row["summary"], TrustLevel[row["taint"]]),
        redaction_kinds=(),
        created_at=row["created_at"],
        expires_at=row["expires_at"],
    )


def _is_erased_since(conn: sqlite3.Connection, tenant_id: str, audit_seq: int) -> bool:
    row = conn.execute(
        # "+": by seq, so only the newest records are read and not the whole trail of the tenant.
        "SELECT 1 FROM audit_trail_decisions WHERE seq > ? AND +tenant_id = ? "
        "AND decision_type = ? LIMIT 1",
        (audit_seq, tenant_id, ERASURE_RECORD),
    ).fetchone()
    return row is not None


def _replaced_blob(
    conn: sqlite3.Connection, tenant_id: str, new: NewSummary, store: BlobStore | None
) -> set[str]:
    """Refuse a subject change; return the blob the rewrite drops (needs a blob store)."""
    row = conn.execute(
        "SELECT subject_ref, blob_ref FROM case_summaries WHERE tenant_id = ? AND summary_id = ?",
        (tenant_id, new.summary_id),
    ).fetchone()
    if row is None:
        return set()
    if row["subject_ref"] != new.subject_ref:
        raise SubjectChangeError("a summary rewrite cannot change the data subject")
    old = row["blob_ref"]
    if old is None or old == new.blob_ref:
        return set()
    if store is None:
        raise BlobDirectoryRequiredError("the rewrite drops a blob but no blob store was given")
    return {str(old)}


def _old_taint(conn: sqlite3.Connection, tenant_id: str, summary_id: str) -> tuple[TrustLevel, ...]:
    """The taint of the summary a rewrite replaces (a rewrite never lowers it)."""
    row = conn.execute(
        "SELECT taint FROM case_summaries WHERE tenant_id = ? AND summary_id = ?",
        (tenant_id, summary_id),
    ).fetchone()
    return (TrustLevel[row["taint"]],) if row is not None else ()


def _upsert(conn: sqlite3.Connection, values: tuple[object, ...]) -> None:
    """Insert or rewrite a summary (never its subject: checked before by ``_replaced_blob``)."""
    conn.execute(
        "INSERT INTO case_summaries (tenant_id, summary_id, subject_ref, ticket_id, "
        "summary, taint, blob_ref, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (tenant_id, summary_id) DO UPDATE SET "
        "ticket_id = excluded.ticket_id, summary = excluded.summary, taint = excluded.taint, "
        "blob_ref = excluded.blob_ref, created_at = excluded.created_at, "
        "expires_at = excluded.expires_at",
        values,
    )
