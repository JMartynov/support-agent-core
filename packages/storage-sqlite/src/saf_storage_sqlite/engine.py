"""SQLite WAL engine with FTS5 self-check and network-FS guard.

Two connection profiles: ``default`` (``synchronous=NORMAL``) for analytics and caches and
``ledger`` (``synchronous=FULL``) for ``execution_ledger`` and the audit trail.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Literal

from .errors import FTS5UnavailableError, NewerDatabaseError, UnsafeFilesystemError

log = logging.getLogger(__name__)

Profile = Literal["default", "ledger"]
NETWORK_FS = frozenset({"nfs", "nfs4", "cifs", "smbfs", "smb3", "afs", "9p", "fuse.sshfs"})
SCHEMA_VERSION = 7
MIGRATIONS = (
    "001_initial_11_tables.sql",
    "002_generic_names.sql",
    "003_model_spend.sql",
    "004_restore_state.sql",
    "005_summary_taint.sql",
    "006_search_words.sql",
    "007_held_articles.sql",
)
#: Tables whose rows a clean-up by tenant may delete. ``model_spend`` is not among them:
#: deleting its rows would give the money of the day back. ``restore_state`` belongs to the file.
TABLES = (
    "ticket_shadow",
    "audit_events",
    "execution_ledger",
    "knowledge_chunks",
    "workflow_runs",
    "audit_trail_decisions",
    "feedback_events",
    "sync_cursors",
    "message_dag",
    "case_summaries",
    "customer_facts",
)
SYNCHRONOUS = {"default": "NORMAL", "ledger": "FULL"}


def detect_fs_type(path: Path, mounts_file: Path = Path("/proc/mounts")) -> str | None:
    """File-system type of ``path`` from ``/proc/mounts`` (Linux); ``None`` when unknown."""
    if str(path).startswith(("\\\\", "//")):  # Windows UNC path: a network share
        return "smbfs"
    if not sys.platform.startswith("linux") or not mounts_file.is_file():
        return None
    target = os.path.realpath(path)
    best, best_type = "", None
    for line in mounts_file.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        mount_point = parts[1].replace("\\040", " ")
        inside = target == mount_point or target.startswith(mount_point.rstrip("/") + "/")
        if inside and len(mount_point) >= len(best):
            best, best_type = mount_point, parts[2]
    return best_type


def fts5_available(conn: sqlite3.Connection) -> bool:
    try:
        conn.execute("CREATE VIRTUAL TABLE temp.saf_fts5_probe USING fts5(x)")
        conn.execute("DROP TABLE temp.saf_fts5_probe")
    except sqlite3.OperationalError:
        return False
    return True


@dataclass(frozen=True)
class Database:
    path: Path

    def connect(self, profile: Profile = "default") -> sqlite3.Connection:
        """Open a connection with the WAL pragmas of the given profile."""
        conn = sqlite3.connect(
            self.path, timeout=5.0, isolation_level=None, check_same_thread=False
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA secure_delete=ON")  # erased personal data is overwritten
        conn.execute(f"PRAGMA synchronous={SYNCHRONOUS[profile]}")
        return conn


def _refuse_newer(version: int) -> None:
    if version > SCHEMA_VERSION:
        raise NewerDatabaseError(
            f"the database has schema version {version}, this program knows up to "
            f"{SCHEMA_VERSION}: use the newer program, or a backup made before the upgrade"
        )


def _apply_migrations(conn: sqlite3.Connection) -> None:
    """Read the version and migrate inside one write transaction (safe with parallel starts)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        _refuse_newer(version)
        for number, name in enumerate(MIGRATIONS, start=1):
            if number <= version:
                continue
            sql = (
                resources.files(__package__)
                .joinpath("migrations", name)
                .read_text(encoding="utf-8")
            )
            for statement in _split_sql(sql):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version={number}")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _enable_wal(conn: sqlite3.Connection, attempts: int = 20) -> str:
    for attempt in range(attempts):
        try:
            return str(conn.execute("PRAGMA journal_mode=WAL").fetchone()[0])
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or attempt == attempts - 1:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise AssertionError("unreachable")  # pragma: no cover


def _split_sql(sql: str) -> list[str]:
    """Split a migration into statements; ``sqlite3.complete_statement`` keeps triggers whole."""
    statements, buffer = [], ""
    for line in sql.splitlines(keepends=True):
        if not buffer and line.lstrip().startswith("--"):
            continue
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise ValueError("incomplete SQL statement at the end of the migration")
    return statements


def init_db(
    path: Path | str,
    *,
    allow_unsafe_fs: bool = False,
    fs_type_detector: Callable[[Path], str | None] = detect_fs_type,
    fts5_check: Callable[[sqlite3.Connection], bool] = fts5_available,
) -> Database:
    """Create or upgrade the database at ``path`` and return it."""
    db_path = Path(path)
    fs_type = fs_type_detector(db_path.parent if not db_path.exists() else db_path)
    if fs_type and fs_type.lower() in NETWORK_FS:
        message = f"database on network file system {fs_type!r}: WAL is unsafe there"
        if not allow_unsafe_fs:
            raise UnsafeFilesystemError(message)
        log.critical("%s (allow_unsafe_fs=True)", message)
    db = Database(db_path)
    conn = db.connect("ledger")
    try:
        if not fts5_check(conn):
            raise FTS5UnavailableError(
                f"SQLite {sqlite3.sqlite_version} has no FTS5 module; install a Python/SQLite "
                "build with FTS5 enabled"
            )
        mode = _enable_wal(conn)
        if str(mode).lower() != "wal":
            raise UnsafeFilesystemError(f"could not enable WAL (journal_mode={mode})")
        _apply_migrations(conn)
    finally:
        conn.close()
    return db
