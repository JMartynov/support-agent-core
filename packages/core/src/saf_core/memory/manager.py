"""3-layer memory facade: working ``message_dag``, episodic ``case_summaries`` and
semantic ``customer_facts``, plus TTL purge and GDPR subject erasure.

``MemoryManager`` keeps no read cache of its own: every read goes to SQLite, so an erasure or
expiry done by another process (e.g. ``saf-cli gdpr delete-subject``) is honoured at once. Hosts
that cache memory data register a ``SubjectCache``; ``delete_subject`` evicts the subject from all
of them — also when the blob or staging clean-up fails — before it writes the audit record.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from saf_storage_sqlite import Database

from ..reliability.audit_trail import AuditTrailWriter
from .blob_pending import clean_blobs
from .blobs import BlobDeletion, BlobStore
from .clock import Clock, opened, utc_now, write_transaction
from .dag import DagMessage, MessageDag, NewMessage
from .facts import (
    DEFAULT_FACT_ALLOWLIST,
    CustomerFact,
    CustomerFacts,
    EffectiveFact,
    FactWrite,
    check_allowlist,
    resolve_effective_fact,
)
from .retention import (
    MARKS_KEPT,
    BlobCleanupHook,
    ErasedRows,
    PurgeReport,
    SubjectDeletionReport,
    dry_run_subject,
    erase_subject_rows,
    purge_expired,
)
from .subject_links import forget_exports, remove_staging_lines, safe_staging_path
from .summaries import ERASURE_RECORD, CaseSummaries, CaseSummary, NewSummary

#: Sliding TTL of ``message_dag`` (default 30 days).
DEFAULT_MESSAGE_TTL = timedelta(days=30)
#: [proposed] The spec gives no number for ``case_summaries``; the same 30 days is used.
DEFAULT_SUMMARY_TTL = timedelta(days=30)


class SubjectCache(Protocol):
    """A cache that may hold data of a data subject (evicted on GDPR erasure)."""

    def evict_subject(self, tenant_id: str, subject_ref: str) -> int: ...


@dataclass(frozen=True)
class MemoryConfig:
    message_ttl: timedelta = DEFAULT_MESSAGE_TTL
    summary_ttl: timedelta = DEFAULT_SUMMARY_TTL
    fact_allowlist: frozenset[str] = DEFAULT_FACT_ALLOWLIST
    #: Out-of-band blob store: blobs a summary rewrite drops, expired rows' blobs and erased
    #: subjects' blobs are deleted there (``None``: such operations are refused).
    blob_store: BlobStore | None = None

    def __post_init__(self) -> None:
        if self.message_ttl <= timedelta(0) or self.summary_ttl <= timedelta(0):
            raise ValueError("memory TTLs must be positive")
        check_allowlist(self.fact_allowlist)


@dataclass(frozen=True)
class ErasureTargets:
    """Where a subject's data lives outside SQLite: the blob store and golden-staging files."""

    blob_store: BlobStore | None = None
    staging_files: tuple[Path, ...] = ()


@dataclass
class _Cleanup:
    """Clean-up after the erasure commit. Every step runs; a failure is recorded (labels only)
    and never stops the next step, the cache eviction or the audit record."""

    tenant_id: str
    blobs: BlobDeletion | None = None
    staging_lines: int = 0
    cleaned: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def _error(self, label: str) -> None:
        if label not in self.errors:
            self.errors.append(label)

    def run(self, db: Database, rows: ErasedRows, targets: ErasureTargets) -> None:
        self.errors.extend(rows.errors)
        if targets.blob_store is not None:
            self.blobs = clean_blobs(db, targets.blob_store, rows.orphaned_blobs, self.tenant_id)
        for path in dict.fromkeys([*targets.staging_files, *rows.staging_files]):
            self._clean_staging(path, rows.staging_candidates)

    def _clean_staging(self, path: Path, candidates: set[str]) -> None:
        safe = safe_staging_path(path)
        if safe is None:  # not a .jsonl file, or a symlink out of its directory: never rewritten
            self._error("staging_path_refused")
            return
        try:
            self.staging_lines += remove_staging_lines(safe, candidates)
        except (OSError, ValueError):  # e.g. unreadable or not UTF-8: the next file still runs
            self._error("cleanup_io_error")
        else:
            self.cleaned.append(path)

    def report(self, rows: ErasedRows, evicted: int) -> SubjectDeletionReport:
        return SubjectDeletionReport(
            dry_run=False,
            counts=rows.counts,
            blob_refs=rows.blob_refs,
            blobs=self.blobs,
            caches_evicted=evicted,
            staging_lines=self.staging_lines,
            errors=tuple(self.errors),
        )


class MemoryManager:
    def __init__(
        self,
        db: Database,
        *,
        clock: Clock = utc_now,
        config: MemoryConfig | None = None,
        audit: AuditTrailWriter | None = None,
    ) -> None:
        self.config = config or MemoryConfig()
        self._db = db
        self._clock = clock
        self._audit = audit or AuditTrailWriter(db)
        self.blob_store = self.config.blob_store
        self.dag = MessageDag(db, clock, self.config.message_ttl)
        self.summaries = CaseSummaries(db, clock, self.config.summary_ttl)
        self.facts = CustomerFacts(db, clock, self.config.fact_allowlist)
        self._caches: list[SubjectCache] = []

    def register_cache(self, cache: SubjectCache) -> None:
        self._caches.append(cache)

    # ---------------------------------------------------------------- working memory

    def append_message(self, tenant_id: str, message: NewMessage) -> DagMessage:
        return self.dag.append(tenant_id, message)

    def edit_message(self, tenant_id: str, message_id: str, replacement: NewMessage) -> DagMessage:
        return self.dag.edit(tenant_id, message_id, replacement)

    def reconstruct_linear_path(
        self, tenant_id: str, session_id: str, leaf_msg_id: str
    ) -> list[DagMessage]:
        return self.dag.reconstruct_linear_path(tenant_id, session_id, leaf_msg_id)

    # ---------------------------------------------------------------- episodic memory

    def write_case_summary(self, tenant_id: str, summary: NewSummary) -> CaseSummary:
        """Write or rewrite a summary; a blob the rewrite replaces goes to the blob store."""
        return self.summaries.write(tenant_id, summary, self.blob_store)

    def get_case_summary(self, tenant_id: str, summary_id: str) -> CaseSummary | None:
        return self.summaries.get(tenant_id, summary_id)

    # ---------------------------------------------------------------- semantic memory

    def set_fact(self, tenant_id: str, subject_ref: str, fact: FactWrite) -> CustomerFact:
        return self.facts.set_fact(tenant_id, subject_ref, fact)

    def get_fact(self, tenant_id: str, subject_ref: str, key: str) -> CustomerFact | None:
        return self.facts.get_fact(tenant_id, subject_ref, key)

    def effective_fact(
        self, tenant_id: str, subject_ref: str, key: str, live_value: str | None
    ) -> EffectiveFact:
        """The live system of record wins; memory only fills a gap."""
        return resolve_effective_fact(live_value, self.get_fact(tenant_id, subject_ref, key))

    # ---------------------------------------------------------------- retention / GDPR

    def purge_expired(
        self,
        tenant_id: str,
        now: datetime | None = None,
        blob_cleanup_hook: BlobCleanupHook | None = None,
        marks_kept: timedelta = MARKS_KEPT,
    ) -> PurgeReport:
        """Delete expired rows; their unreferenced blobs go to ``blob_cleanup_hook`` or, by
        default, to the configured blob store: recorded as pending in the purge transaction and
        removed after the commit (the report then carries the file counts)."""
        at = now or self._clock()
        if blob_cleanup_hook is not None or self.blob_store is None:
            return purge_expired(self._db, tenant_id, at, blob_cleanup_hook, marks_kept)
        report = purge_expired(self._db, tenant_id, at, self.blob_store, marks_kept)
        blobs = clean_blobs(self._db, self.blob_store, report.recorded, tenant_id)
        return replace(report, blobs=blobs)

    def delete_subject(
        self,
        tenant_id: str,
        subject_ref: str,
        *,
        confirm: bool = False,
        targets: ErasureTargets | None = None,
    ) -> SubjectDeletionReport:
        """Dry run (counts) unless ``confirm``. With ``confirm``: erase the rows, then blobs and
        staging lines, evict host caches and append a counts-only audit record (the last two
        also when the clean-up fails). The rows are already erased when the audit record is
        written: a failed audit write is reported as ``audit_write_failed``, never raised."""
        if not confirm:
            return dry_run_subject(self._db, tenant_id, subject_ref)
        chosen = targets or ErasureTargets(self.blob_store)
        rows = erase_subject_rows(self._db, tenant_id, subject_ref, blob_store=chosen.blob_store)
        cleanup = _Cleanup(tenant_id)
        try:
            cleanup.run(self._db, rows, chosen)
            self._forget_cleaned(tenant_id, subject_ref, cleanup)
        finally:
            evicted = self._evict(tenant_id, subject_ref, cleanup)
            report = self._audited(tenant_id, cleanup.report(rows, evicted))
        return self._again(tenant_id, subject_ref, report)

    def _again(
        self, tenant_id: str, subject_ref: str, report: SubjectDeletionReport
    ) -> SubjectDeletionReport:
        """A ticket that was in work can write a summary until the audit record is there; from then
        on ``CaseSummaries.write`` refuses it."""
        try:
            self.summaries.delete_of(tenant_id, subject_ref)
        except sqlite3.Error:
            return replace(report, errors=(*report.errors, "late_summaries_not_deleted"))
        return report

    def _evict(self, tenant_id: str, subject_ref: str, cleanup: _Cleanup) -> int:
        """Evict the subject from every host cache; a failing cache is recorded
        (``cache_evict_failed``) and never stops the next cache or the audit record."""
        evicted = 0
        for cache in self._caches:
            try:
                evicted += cache.evict_subject(tenant_id, subject_ref)
            except Exception:  # noqa: BLE001 - host code: any failure is reported, never raised
                cleanup._error("cache_evict_failed")
        return evicted

    def _audited(self, tenant_id: str, report: SubjectDeletionReport) -> SubjectDeletionReport:
        try:
            entry = self._audit.append(
                tenant_id,
                ERASURE_RECORD,
                {
                    "action": ERASURE_RECORD,
                    "status": "DELETED" if report.ok else "DELETED_CLEANUP_INCOMPLETE",
                    "reasons": report.audit_labels(),
                },
            )
        except sqlite3.Error:  # after the commit: report it, never "nothing was changed"
            return replace(report, errors=(*report.errors, "audit_write_failed"))
        return replace(report, audit_entry_hash=entry)

    def _forget_cleaned(self, tenant_id: str, subject_ref: str, cleanup: _Cleanup) -> None:
        """Drop the export records of staging files that are clean; a failed file keeps its
        record, so a rerun of the erasure cleans it."""
        try:
            with opened(self._db) as conn, write_transaction(conn):
                forget_exports(conn, tenant_id, subject_ref, cleanup.cleaned)
        except sqlite3.Error:
            cleanup._error("staging_record_error")
