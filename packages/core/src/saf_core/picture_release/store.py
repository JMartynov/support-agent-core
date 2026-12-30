"""Releases of single pictures, in their own SQLite file: ids (also the staff id of
the person who released), hashes and times.

The MCP server reads it and deletes old rows at its start. It holds no signature: whoever can write
files as the engineer's user could also register an approver or read the ticket with the connector's
key. The passphrase keeps a release from happening by accident or from inside a chat; it is no wall
against that user.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..file_version import check_file_version

_SCHEMA = """CREATE TABLE IF NOT EXISTS picture_releases (
    release_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, ticket_id TEXT NOT NULL,
    file_id TEXT NOT NULL, sha256 TEXT NOT NULL, approver_id TEXT NOT NULL,
    released_at TEXT NOT NULL, expires_at TEXT NOT NULL, withdrawn_at TEXT)"""


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class Release:
    release_id: str
    tenant_id: str
    ticket_id: str
    file_id: str
    #: Of the file in the ticket. Another content is another picture.
    sha256: str
    approver_id: str
    released_at: str
    expires_at: str
    withdrawn_at: str | None = None

    def is_live(self, now: datetime) -> bool:
        return self.withdrawn_at is None and self.released_at <= _iso(now) < self.expires_at

    def state(self, now: datetime) -> str:
        if self.withdrawn_at is not None:
            return "WITHDRAWN"
        return "RELEASED" if self.is_live(now) else "EXPIRED"


_NAMES = tuple(f.name for f in fields(Release))


#: See ``check_file_version``.
FILE_VERSION = 1


class ReleaseStore:
    def __init__(self, path: Path, retention_days: int = 30) -> None:
        self.path = path
        self.retention_days = retention_days
        with self._transaction() as conn:
            check_file_version(conn, path, "released_pictures", FILE_VERSION)
            conn.execute(_SCHEMA)

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._open() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def add(self, release: Release) -> None:
        """An earlier release of the same file ends with it."""
        with self._transaction() as conn:
            conn.execute(
                "UPDATE picture_releases SET withdrawn_at = :released_at WHERE withdrawn_at IS NULL"
                " AND tenant_id = :tenant_id AND ticket_id = :ticket_id AND file_id = :file_id",
                asdict(release),
            )
            conn.execute(
                "INSERT INTO picture_releases VALUES (:release_id, :tenant_id, :ticket_id,"
                " :file_id, :sha256, :approver_id, :released_at, :expires_at, :withdrawn_at)",
                asdict(release),
            )

    def of_tenant(self, tenant_id: str, ticket_id: str | None = None) -> list[Release]:
        """Oldest first."""
        with self._open() as conn:
            rows = conn.execute(
                "SELECT * FROM picture_releases WHERE tenant_id = :tenant"
                " AND (:ticket IS NULL OR ticket_id = :ticket) ORDER BY released_at, rowid",
                {"tenant": tenant_id, "ticket": ticket_id},
            ).fetchall()
        return [Release(**{name: row[name] for name in _NAMES}) for row in rows]

    def live(self, tenant_id: str, ticket_id: str, file_id: str, now: datetime) -> Release | None:
        found = [r for r in self.of_tenant(tenant_id, ticket_id) if r.file_id == file_id]
        return next((r for r in reversed(found) if r.is_live(now)), None)

    def withdraw(self, release_id: str, now: datetime) -> None:
        with self._transaction() as conn:
            conn.execute(
                "UPDATE picture_releases SET withdrawn_at = ? WHERE release_id = ?"
                " AND withdrawn_at IS NULL",
                (_iso(now), release_id),
            )

    def purge(self, now: datetime) -> None:
        old = _iso(now - timedelta(days=self.retention_days))
        with self._transaction() as conn:
            conn.execute("DELETE FROM picture_releases WHERE expires_at <= ?", (old,))


def new_release(
    who: tuple[str, str], where: tuple[str, str], sha256: str, times: tuple[datetime, datetime]
) -> Release:
    """``who``: tenant and approver; ``where``: ticket and file; ``times``: from and until."""
    (tenant, approver), (ticket, file) = who, where
    start, end = map(_iso, times)
    return Release(
        f"picture_{uuid.uuid4().hex}", tenant, ticket, file, sha256, approver, start, end
    )
