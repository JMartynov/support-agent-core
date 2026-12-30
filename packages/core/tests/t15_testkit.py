"""Shared helpers of the memory tests."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from saf_core.memory import (
    BlobStore,
    ErasureTargets,
    FactWrite,
    MemoryManager,
    NewMessage,
    NewSummary,
    TaintedText,
    TrustLevel,
)
from saf_core.reliability import AuditTrailWriter
from saf_storage_sqlite import Database, init_db

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
T = "tenant_t15"
EMAIL = "jane.doe" + "@" + "example.test"


def make_db(tmp_path: Path) -> Database:
    return init_db(tmp_path / "memory.db", fs_type_detector=lambda _p: "ext4")


class Clock:
    def __init__(self, at: datetime = NOW) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


def manager(db: Database, clock: Clock | None = None) -> MemoryManager:
    return MemoryManager(db, clock=clock or Clock())


def msg(mid: str, parent: str | None, *, subject: str = "subj_A", **extra: str) -> NewMessage:
    return NewMessage(
        session_id=extra.pop("session", "s1"),
        subject_ref=subject,
        message_id=mid,
        parent_message_id=parent,
        content=f"content of {mid}",
        **extra,
    )


def ids(path: Sequence[object]) -> list[str]:
    return [m.message_id for m in path]  # type: ignore[attr-defined]


def rows(db: Database, sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    conn = db.connect()
    try:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def count(db: Database, table: str, subject: str | None = None) -> int:
    where = " WHERE subject_ref = ?" if subject else ""
    params: tuple[object, ...] = (subject,) if subject else ()
    return int(str(rows(db, f"SELECT COUNT(*) FROM {table}{where}", params)[0][0]))  # noqa: S608


def _insert_raw(db: Database, mid: str, parent: str | None) -> None:
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO message_dag (tenant_id, message_id, parent_message_id, subject_ref, "
            "ticket_id, created_at, expires_at) VALUES (?, ?, ?, 'subj_A', 's1', ?, ?)",
            (T, mid, parent, NOW.isoformat(), (NOW + timedelta(days=1)).isoformat()),
        )
    finally:
        conn.close()


def _seed_subjects(db: Database, blobs: Path) -> None:
    mm = manager(db)
    for subject, session in (("subj_A", "sa"), ("subj_B", "sb")):
        mm.append_message(
            T,
            msg(f"{subject}_m1", None, subject=subject, session=session, blob_ref=f"{subject}.bin"),
        )
        (blobs / f"{subject}.bin").write_bytes(b"FAKE_attachment")
        mm.write_case_summary(
            T,
            NewSummary(
                subject, f"{subject}_sum", TaintedText("case", TrustLevel.UNTRUSTED_EXTERNAL)
            ),
        )
        mm.set_fact(T, subject, FactWrite("preferred_language", "de", "crm"))
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO knowledge_chunks (tenant_id, chunk_id, source_type, visibility, status, "
            "language, source_updated_at, source_hash, title, body, subject_ref) VALUES "
            "(?, 'personal_A', 'approved_solution', 'internal', 'draft', 'en', ?, 'h', "
            "'Personal fragment', 'zebrafragment text', 'subj_A')",
            (T, NOW.isoformat()),
        )
    finally:
        conn.close()
    AuditTrailWriter(db).append(T, "AUTO_INTERNAL_NOTE", {"action": "AUTO_INTERNAL_NOTE"})


def erasure_copy(db_path: Path) -> list[str]:
    """The second copy of the list of erasures, in another folder than the database."""
    folder = db_path.parent / "other-disk"
    folder.mkdir(exist_ok=True)
    return ["--erasure-copy", str(folder / "saf_erasures.jsonl")]


def _gdpr(db: Database, *extra: str) -> list[str]:
    copy = erasure_copy(db.path) if "--confirm" in extra else []
    return [
        "gdpr",
        "delete-subject",
        "--tenant",
        T,
        "--subject",
        "subj_A",
        "--db",
        str(db.path),
        *copy,
        *extra,
    ]


def _raw_blob_row(db: Database, mid: str, subject: str, blob_ref: str) -> None:
    """A row written around the API (legacy data or another writer): bypasses validation."""
    conn = db.connect()
    try:
        conn.execute(
            "INSERT INTO message_dag (tenant_id, message_id, subject_ref, ticket_id, blob_ref, "
            "created_at, expires_at) VALUES (?, ?, ?, 'raw', ?, ?, ?)",
            (T, mid, subject, blob_ref, NOW.isoformat(), (NOW + timedelta(days=1)).isoformat()),
        )
    finally:
        conn.close()


def _raw_bytes(db: Database, needle: bytes) -> list[str]:
    """Where ``needle`` still sits as raw bytes: FTS index pages and the database files.
    The index holds word stems: ``needle`` must be one, or nothing is ever found."""
    found = [
        "knowledge_fts_data"
        for (block,) in rows(db, "SELECT block FROM knowledge_fts_data")
        if isinstance(block, bytes) and needle in block
    ]
    for path in (db.path, Path(f"{db.path}-wal")):
        if path.exists() and needle in path.read_bytes():
            found.append(path.name)
    return found


def _lock_blob(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Make removing the blob file ``name`` fail with an OSError (as a locked file does)."""
    real_unlink = Path.unlink

    def failing_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == name:
            raise PermissionError("FAKE_locked")
        real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", failing_unlink)


class RecordingCache:
    def __init__(self) -> None:
        self.evicted: list[str] = []

    def evict_subject(self, tenant_id: str, subject_ref: str) -> int:
        self.evicted.append(subject_ref)
        return 1


def _last_decision(db: Database) -> str:
    sql = "SELECT decision_json FROM audit_trail_decisions ORDER BY seq DESC LIMIT 1"
    return str(rows(db, sql)[0][0])


def _blob_targets(blobs: Path) -> ErasureTargets:
    return ErasureTargets(BlobStore(blobs))
