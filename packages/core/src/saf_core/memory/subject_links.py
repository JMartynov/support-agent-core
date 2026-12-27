"""Data-subject links of review-queue artefacts (T-15 FR-15-04/05, ADR-010).

``feedback_events`` has no ``subject_ref`` column (frozen T-04 schema), yet an operator correction
can be derived from one customer's ticket. ``saf_feedback_subjects`` links such a feedback event to
its subject so that GDPR erasure removes the event (and the golden-staging lines of the candidate
made from it). ``saf_staging_exports`` records which golden-staging file a subject's approved
candidate was exported to, so erasure cleans that file without being told about it (a record is
dropped once the file is clean). Both tables are created on first use by this module; they hold
ids and file paths only.

The staging rewrite is atomic (a unique temporary file in the same directory, then
``os.replace``) and re-reads the file before replacing it: a line appended meanwhile is kept.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from collections.abc import Collection
from pathlib import Path
from typing import NamedTuple

from ..knowledge.engine import QUEUE_PREFIX

EXPORTS = "saf_staging_exports"
_EXPORTS_DDL = (
    f"CREATE TABLE IF NOT EXISTS {EXPORTS} ("
    "tenant_id TEXT NOT NULL, candidate_id TEXT NOT NULL, subject_ref TEXT NOT NULL, "
    "path TEXT NOT NULL, PRIMARY KEY (tenant_id, candidate_id, path))"
)
_MAX_REWRITE_TRIES = 5
_BOM = b"\xef\xbb\xbf"  # UTF-8 byte-order mark (some editors write one)
TABLE = "saf_feedback_subjects"
_DDL = (
    f"CREATE TABLE IF NOT EXISTS {TABLE} ("
    "tenant_id TEXT NOT NULL, feedback_id INTEGER NOT NULL, subject_ref TEXT NOT NULL, "
    "PRIMARY KEY (tenant_id, feedback_id))"
)


def _exists(conn: sqlite3.Connection, table: str = TABLE) -> bool:
    found = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return found is not None


def link_feedback(
    conn: sqlite3.Connection, tenant_id: str, feedback_id: int, subject_ref: str
) -> None:
    conn.execute(_DDL)
    conn.execute(
        f"INSERT OR REPLACE INTO {TABLE} (tenant_id, feedback_id, subject_ref) "  # noqa: S608
        "VALUES (?, ?, ?)",
        (tenant_id, feedback_id, subject_ref),
    )


def subject_of_feedback(conn: sqlite3.Connection, tenant_id: str, feedback_id: int) -> str | None:
    if not _exists(conn):
        return None
    row = conn.execute(
        f"SELECT subject_ref FROM {TABLE} WHERE tenant_id = ? AND feedback_id = ?",  # noqa: S608
        (tenant_id, feedback_id),
    ).fetchone()
    return str(row[0]) if row is not None else None


def linked_feedback(conn: sqlite3.Connection, tenant_id: str, subject_ref: str) -> list[int]:
    if not _exists(conn):
        return []
    rows = conn.execute(
        f"SELECT feedback_id FROM {TABLE} WHERE tenant_id = ? AND subject_ref = ? "  # noqa: S608
        "ORDER BY feedback_id",
        (tenant_id, subject_ref),
    ).fetchall()
    return [int(r[0]) for r in rows]


def erase_feedback(conn: sqlite3.Connection, tenant_id: str, feedback_ids: Collection[int]) -> int:
    """Delete the linked feedback events and their links (inside the caller's transaction)."""
    deleted = 0
    for feedback_id in feedback_ids:
        deleted += conn.execute(
            "DELETE FROM feedback_events WHERE tenant_id = ? AND id = ?", (tenant_id, feedback_id)
        ).rowcount
        conn.execute(
            f"DELETE FROM {TABLE} WHERE tenant_id = ? AND feedback_id = ?",  # noqa: S608
            (tenant_id, feedback_id),
        )
    return deleted


def queue_candidates(conn: sqlite3.Connection, tenant_id: str, subject_ref: str) -> set[str]:
    """The subject's review-queue chunk ids (read before they are erased)."""
    rows = conn.execute(
        "SELECT chunk_id FROM knowledge_chunks WHERE tenant_id = ? AND subject_ref = ? "
        "AND substr(chunk_id, 1, ?) = ?",
        (tenant_id, subject_ref, len(QUEUE_PREFIX), QUEUE_PREFIX),
    ).fetchall()
    return {str(r[0]) for r in rows}


class StagingExport(NamedTuple):
    """An approved candidate of a data subject, exported to a golden-staging file."""

    tenant_id: str
    candidate_id: str
    subject_ref: str
    path: Path


def record_export(conn: sqlite3.Connection, export: StagingExport) -> None:
    """Record an export to a staging file that ``safe_staging_path`` accepts (else nothing)."""
    tenant_id, candidate_id, subject_ref, raw_path = export
    path = safe_staging_path(raw_path)
    if path is None:
        return
    conn.execute(_EXPORTS_DDL)
    conn.execute(
        f"INSERT OR IGNORE INTO {EXPORTS} (tenant_id, candidate_id, subject_ref, path) "  # noqa: S608
        "VALUES (?, ?, ?, ?)",
        (tenant_id, candidate_id, subject_ref, str(path)),
    )


def exports_of_subject(
    conn: sqlite3.Connection, tenant_id: str, subject_ref: str
) -> tuple[set[str], tuple[Path, ...]]:
    """(candidate ids, staging files) recorded for the subject's exported candidates."""
    if not _exists(conn, EXPORTS):
        return set(), ()
    rows = conn.execute(
        f"SELECT candidate_id, path FROM {EXPORTS} WHERE tenant_id = ? "  # noqa: S608
        "AND subject_ref = ? ORDER BY path",
        (tenant_id, subject_ref),
    ).fetchall()
    return {str(r[0]) for r in rows}, tuple(dict.fromkeys(Path(r[1]) for r in rows))


def forget_exports(
    conn: sqlite3.Connection, tenant_id: str, subject_ref: str, paths: Collection[Path]
) -> None:
    """Drop the records of staging files that are clean now."""
    if not paths or not _exists(conn, EXPORTS):
        return
    conn.executemany(
        f"DELETE FROM {EXPORTS} WHERE tenant_id = ? AND subject_ref = ? AND path = ?",  # noqa: S608
        [(tenant_id, subject_ref, str(p.resolve())) for p in paths],
    )


def safe_staging_path(path: Path) -> Path | None:
    """The resolved staging file, or ``None`` when it is not a ``.jsonl`` path or is a symlink
    that leads out of its directory (a recorded path is checked again before it is rewritten)."""
    if path.suffix != ".jsonl":
        return None
    resolved = path.resolve()
    if path.is_symlink() and resolved.parent != path.parent.resolve():
        return None
    return resolved


def remove_staging_lines(path: Path, candidates: Collection[str]) -> int:
    """Rewrite a staging JSONL without the lines of ``candidates`` (atomic replace); returns how
    many lines were removed. Only ``\\n`` ends a line (JSON written with ``ensure_ascii=False`` may
    hold U+2028 and similar raw), and every kept line is written back byte for byte, with its own
    line ending (LF or CRLF); a leading UTF-8 byte-order mark is kept and not part of the first
    line. A missing file removes nothing. Raises ``OSError`` or ``ValueError`` (a file that is not
    UTF-8, or a line that is not a JSON object but mentions one of ``candidates``: it cannot be
    proven clean) and then leaves the file unchanged."""
    if not candidates or not path.is_file():
        return 0
    for _ in range(_MAX_REWRITE_TRIES):
        data = path.read_bytes()
        bom = _BOM if data.startswith(_BOM) else b""
        chunks = _lines(data[len(bom) :])
        kept = [c for c in chunks if not _is_candidate_line(c, candidates)]
        removed = len(chunks) - len(kept)
        if not removed or _replace_if_unchanged(path, data, bom + b"".join(kept)):
            return removed
    raise OSError("the staging file kept changing during the rewrite")


def _lines(data: bytes) -> list[bytes]:
    """The lines of ``data``, each with its own ending; only LF ends a line. A file that is not
    UTF-8 is refused (``ValueError``), never rewritten."""
    data.decode("utf-8")
    return [chunk for chunk in re.split(rb"(?<=\n)", data) if chunk]


def _is_candidate_line(chunk: bytes, candidates: Collection[str]) -> bool:
    """Whether the line is the staging line of one of ``candidates``. Fails closed: a line that
    is not a JSON object yet mentions a candidate id raises ``ValueError`` (never kept silently)."""
    text = chunk.decode("utf-8").rstrip("\r\n")
    try:
        row = json.loads(text)
    except json.JSONDecodeError:
        row = None
    if isinstance(row, dict):
        return row.get("candidate_id") in candidates
    if any(candidate in text for candidate in candidates):
        raise ValueError("an unparseable staging line mentions an erased candidate")
    return False


def _replace_if_unchanged(path: Path, original: bytes, content: bytes) -> bool:
    """Write ``content`` to a unique temporary file and move it over ``path`` unless the file
    changed since it was read (then ``False``: the caller reads it again)."""
    handle, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(content)
        if path.read_bytes() != original:
            return False
        os.replace(tmp, path)
        return True
    finally:
        Path(tmp).unlink(missing_ok=True)
