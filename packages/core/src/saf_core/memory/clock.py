"""Injected clock and ISO-8601 helpers shared by the memory layers."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from saf_storage_sqlite import Database

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(value: datetime) -> str:
    """Aware UTC ISO-8601 text; a naive datetime is refused (ambiguous expiry)."""
    if value.tzinfo is None:
        raise ValueError("memory timestamps must be timezone-aware")
    return value.astimezone(UTC).isoformat()


def parse_iso(text: str) -> datetime:
    """Parse an ISO-8601 timestamp that carries a timezone (``Z`` or an offset)."""
    value = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("timestamp needs a timezone (Z or +HH:MM)")
    return value.astimezone(UTC)


@contextmanager
def write_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """``BEGIN IMMEDIATE`` … ``COMMIT``; rolled back on any error."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


@contextmanager
def opened(db: Database) -> Iterator[sqlite3.Connection]:
    """A default-profile connection, closed afterwards."""
    conn = db.connect("default")
    try:
        yield conn
    finally:
        conn.close()


def checkpoint(conn: sqlite3.Connection) -> None:
    """Empty the write-ahead log, which still holds pages with erased text."""
    if conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:  # a reader kept old frames
        raise sqlite3.OperationalError("WAL checkpoint was blocked")
