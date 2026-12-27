"""Working memory: the ``message_dag`` of a conversation (T-15 FR-15-01).

Messages are never overwritten. An edit appends a sibling (same ``parent_message_id``), so the old
branch stays intact; ``reconstruct_linear_path`` walks from a leaf to the root and returns the
strictly linear history of that branch. The walk refuses cycles, broken parents and links into
another session (``CorruptedDAGError``) and is bounded by the number of rows, so corrupted data
can never make it loop.

The table has no session column: the conversation key (a ticket id in Flow A, a chat session in
Flow B) is kept in ``message_dag.ticket_id``. Only a SHA-256 of the content is stored; the content
itself lives in the out-of-band blob store (``blob_ref``). Expiry slides: appending a message
extends ``expires_at`` of the whole path it extends (never shortens it). Blob references are
validated on write (``check_blob_ref``).
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import timedelta

from saf_storage_sqlite import Database

from .blobs import check_blob_ref
from .clock import Clock, iso, opened, write_transaction
from .errors import (
    CorruptedDAGError,
    DuplicateMessageError,
    MemoryLayerError,
    MessageNotFoundError,
)

_COLUMNS = (
    "message_id, parent_message_id, ticket_id, subject_ref, content_hash, blob_ref, "
    "created_at, expires_at"
)
_LIVE = "(expires_at IS NULL OR julianday(expires_at) > julianday(?))"
#: Upper bound of live messages per session read in one walk (bounded memory and time).
MAX_SESSION_MESSAGES = 10_000
#: Sliding TTL only ever extends an expiry: a shared ancestor is never shortened.
_EXTEND = (
    "UPDATE message_dag SET expires_at = CASE WHEN expires_at IS NULL "
    "OR julianday(expires_at) >= julianday(?) THEN expires_at ELSE ? END "
    "WHERE tenant_id = ? AND message_id = ?"
)


@dataclass(frozen=True)
class DagMessage:
    message_id: str
    parent_message_id: str | None
    session_id: str
    subject_ref: str
    content_hash: str | None
    blob_ref: str | None
    created_at: str
    expires_at: str | None


@dataclass(frozen=True)
class NewMessage:
    """What ``MessageDag.append`` writes."""

    session_id: str
    subject_ref: str
    message_id: str
    parent_message_id: str | None = None
    content: str | None = None
    blob_ref: str | None = None


def _message(row: sqlite3.Row) -> DagMessage:
    return DagMessage(
        message_id=row["message_id"],
        parent_message_id=row["parent_message_id"],
        session_id=row["ticket_id"],
        subject_ref=row["subject_ref"],
        content_hash=row["content_hash"],
        blob_ref=row["blob_ref"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
    )


def _check_id(value: str, name: str) -> None:
    if not value or len(value) > 128:
        raise ValueError(f"{name} must be 1-128 characters")


def linear_path(rows: dict[str, DagMessage], leaf_msg_id: str) -> list[DagMessage]:
    """Root-to-leaf path of ``leaf_msg_id`` over ``rows`` (one session's messages)."""
    if leaf_msg_id not in rows:
        raise MessageNotFoundError(f"message {leaf_msg_id!r} not found")
    path: list[DagMessage] = []
    seen: set[str] = set()
    current: str | None = leaf_msg_id
    while current is not None:
        if current in seen:
            raise CorruptedDAGError(f"cycle in message_dag at {current!r}")
        message = rows.get(current)
        if message is None:
            raise CorruptedDAGError(f"broken parent reference {current!r}")
        seen.add(current)
        path.append(message)
        current = message.parent_message_id
    path.reverse()
    return path


class MessageDag:
    def __init__(self, db: Database, clock: Clock, ttl: timedelta) -> None:
        self._db = db
        self._clock = clock
        self._ttl = ttl

    def _session_rows(
        self, conn: sqlite3.Connection, tenant_id: str, session_id: str
    ) -> dict[str, DagMessage]:
        rows = conn.execute(
            f"SELECT {_COLUMNS} FROM message_dag "  # noqa: S608 - fixed column list
            f"WHERE tenant_id = ? AND ticket_id = ? AND {_LIVE} LIMIT ?",
            (tenant_id, session_id, iso(self._clock()), MAX_SESSION_MESSAGES + 1),
        ).fetchall()
        if len(rows) > MAX_SESSION_MESSAGES:
            raise MemoryLayerError(
                f"session has more than {MAX_SESSION_MESSAGES} live messages; refusing to walk it"
            )
        return {r["message_id"]: _message(r) for r in rows}

    def append(self, tenant_id: str, new: NewMessage) -> DagMessage:
        """Append a message under ``parent_message_id`` (``None`` = a new root)."""
        for value, name in ((new.session_id, "session_id"), (new.message_id, "message_id")):
            _check_id(value, name)
        check_blob_ref(new.blob_ref)
        now = self._clock()
        expires = iso(now + self._ttl)
        content_hash = (
            hashlib.sha256(new.content.encode("utf-8")).hexdigest()
            if new.content is not None
            else None
        )
        with opened(self._db) as conn, write_transaction(conn):
            rows = self._session_rows(conn, tenant_id, new.session_id)
            ancestors = self._ancestors(rows, new)
            try:
                conn.execute(
                    f"INSERT INTO message_dag (tenant_id, {_COLUMNS}) "  # noqa: S608
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        tenant_id,
                        new.message_id,
                        new.parent_message_id,
                        new.session_id,
                        new.subject_ref,
                        content_hash,
                        new.blob_ref,
                        iso(now),
                        expires,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateMessageError(f"message {new.message_id!r} exists") from exc
            conn.executemany(  # sliding TTL: the path this message extends stays alive
                _EXTEND, [(expires, expires, tenant_id, m.message_id) for m in ancestors]
            )
        return DagMessage(
            new.message_id,
            new.parent_message_id,
            new.session_id,
            new.subject_ref,
            content_hash,
            new.blob_ref,
            iso(now),
            expires,
        )

    @staticmethod
    def _ancestors(rows: dict[str, DagMessage], new: NewMessage) -> list[DagMessage]:
        if new.parent_message_id is None:
            return []
        if new.parent_message_id not in rows:
            raise MessageNotFoundError(f"parent {new.parent_message_id!r} not in the session")
        path = linear_path(rows, new.parent_message_id)
        if any(m.subject_ref != new.subject_ref for m in path):
            raise CorruptedDAGError("a branch cannot change the data subject")
        return path

    def edit(self, tenant_id: str, message_id: str, new: NewMessage) -> DagMessage:
        """Edit = a new sibling of ``message_id`` (same parent); the old branch is kept."""
        with opened(self._db) as conn:
            rows = self._session_rows(conn, tenant_id, new.session_id)
        original = rows.get(message_id)
        if original is None:
            raise MessageNotFoundError(f"message {message_id!r} not found")
        sibling = NewMessage(
            session_id=new.session_id,
            subject_ref=original.subject_ref,
            message_id=new.message_id,
            parent_message_id=original.parent_message_id,
            content=new.content,
            blob_ref=new.blob_ref,
        )
        return self.append(tenant_id, sibling)

    def reconstruct_linear_path(
        self, tenant_id: str, session_id: str, leaf_msg_id: str
    ) -> list[DagMessage]:
        with opened(self._db) as conn:
            rows = self._session_rows(conn, tenant_id, session_id)
        return linear_path(rows, leaf_msg_id)
