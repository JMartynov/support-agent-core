"""Local store of prepared replies and approvals, in its own SQLite file.

Holds the reply text only while it may still be sent, and never longer than the draft's life time;
ids and hashes remain for the retention period. Customer references are keyed hashes. State
changes are conditional updates, so two processes can never both use one approval.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple

from ..file_version import check_file_version
from .doubts import Finding
from .keyed import KeyedHash
from .models import UNSETTLED, Approval, Draft, ReplyRefused, ReplyState, Target

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS reply_drafts (
        reply_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, ticket_id TEXT NOT NULL, text TEXT,
        text_hash TEXT NOT NULL, match_hash TEXT NOT NULL, target TEXT NOT NULL,
        channel TEXT NOT NULL, kb_ids TEXT NOT NULL, template_ids TEXT NOT NULL,
        state TEXT NOT NULL, reason TEXT, message_ref TEXT, delivery TEXT, subject_hash TEXT,
        created_at TEXT NOT NULL, expires_at TEXT NOT NULL, updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS reply_approvals (
        approval_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, ticket_id TEXT NOT NULL,
        reply_id TEXT NOT NULL, text_hash TEXT NOT NULL, target TEXT NOT NULL,
        approver_id TEXT NOT NULL, scripted INTEGER NOT NULL, issued_at TEXT NOT NULL,
        expires_at TEXT NOT NULL, mac TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS own_note_versions (
        tenant_id TEXT NOT NULL, ticket_id TEXT NOT NULL, before TEXT NOT NULL,
        after TEXT NOT NULL, note_ref TEXT NOT NULL, recorded_at TEXT NOT NULL,
        subject_hash TEXT,
        PRIMARY KEY (tenant_id, ticket_id, note_ref))""",
    # One row for each refused draft: only counted, for the approval screen.
    """CREATE TABLE IF NOT EXISTS reply_refusals (
        tenant_id TEXT NOT NULL, ticket_id TEXT NOT NULL, subject_hash TEXT,
        recorded_at TEXT NOT NULL)""",
)
#: Added later. An approval from before has no valid signature for the confirmed passages.
_NEW_COLUMNS = (
    ("reply_drafts", "doubts", "'[]'"),
    ("reply_approvals", "confirmed", "'[]'"),
    ("reply_approvals", "rules_version", "''"),
    ("reply_drafts", "approval_id", "''"),
)
_TARGET_FIELDS = tuple(f.name for f in fields(Target))
_OPEN_STATES = json.dumps([str(state) for state in UNSETTLED])


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _columns(record: Draft | Approval) -> dict[str, Any]:
    """Dataclass → SQLite values (JSON for structures, ISO text for times)."""
    return {f.name: _to_sql(getattr(record, f.name)) for f in fields(record)}


def _to_sql(value: Any) -> Any:
    if isinstance(value, Target):
        return json.dumps({name: getattr(value, name) for name in _TARGET_FIELDS})
    if isinstance(value, tuple):
        return json.dumps(list(value))
    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, bool):
        return int(value)
    return None if value is None else str(value)


_FROM_SQL: dict[str, Any] = {
    "target": lambda raw: Target(**{n: str(json.loads(raw)[n]) for n in _TARGET_FIELDS}),
    "state": ReplyState,
    "kb_ids": lambda raw: tuple(json.loads(raw)),
    "template_ids": lambda raw: tuple(json.loads(raw)),
    "doubts": lambda raw: tuple(json.loads(raw)),
    "confirmed": lambda raw: tuple(Finding(*found) for found in json.loads(raw)),
    "scripted": bool,
    "used": bool,
    **dict.fromkeys(
        ("created_at", "expires_at", "updated_at", "issued_at"), datetime.fromisoformat
    ),
}


def _values(row: sqlite3.Row) -> dict[str, Any]:
    return {name: _FROM_SQL.get(name, lambda v: v)(row[name]) for name in row.keys()}  # noqa: SIM118


def _approval(row: sqlite3.Row) -> Approval:
    """A field that this program does not know may limit the approval, so it is not used."""
    values = _values(row)
    if values.keys() - {f.name for f in fields(Approval)}:
        raise ReplyRefused("approval_from_newer_version")
    return Approval(**values)


def _add_new_columns(conn: sqlite3.Connection) -> None:
    for table, column, default in _NEW_COLUMNS:  # constants of this module
        present = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in present:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT NOT NULL DEFAULT {default}")


#: See ``check_file_version``.
FILE_VERSION = 1


class Counts(NamedTuple):
    """Drafts that were refused, and drafts with doubtful passages."""

    refused: int
    marked: int


@dataclass(frozen=True)
class Outcome:
    """What a settled (or still open) reply is recorded with."""

    state: ReplyState
    reason: str | None = None
    message_ref: str | None = None
    delivery: str | None = None


@dataclass(frozen=True)
class OwnNote:
    """A note this installation wrote, and the ticket versions around it."""

    ref: str
    before: str
    after: str
    recorded_at: datetime
    #: The customer, as in the ticket bundle; stored as a keyed hash.
    requester_ref: str | None = None


class ReplyStore:
    def __init__(self, path: Path, retention_days: int = 30, *, create: bool = True) -> None:
        """``create=False``: refuse a file that is not a reply store yet."""
        self.path = path
        self.retention_days = retention_days
        with self._transaction() as conn:  # the lock lets one of several first starts set it up
            found = "SELECT 1 FROM sqlite_master WHERE name = 'reply_drafts'"
            new = conn.execute(found).fetchone() is None
            if new and not create:
                raise ReplyRefused("not_a_reply_store")
            check_file_version(conn, path, "replies", FILE_VERSION)
            for statement in _SCHEMA:
                conn.execute(statement)
            _add_new_columns(conn)
            self.hashed = KeyedHash(path.with_name(f"{path.name}.key"), new_store=new)
        # Refused while another process is connected for the first time: that one sets it.
        with suppress(sqlite3.OperationalError), self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("PRAGMA secure_delete=ON")
            yield conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def _insert(self, table: str, record: Draft | Approval) -> None:
        values = _columns(record)
        names = ", ".join(values)
        marks = ", ".join(f":{name}" for name in values)
        with self._connect() as conn:  # table and column names are constants of this module
            conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", values)  # noqa: S608

    def _clear_log(self) -> None:
        """Removed text must not survive in the write-ahead log."""
        with self._connect() as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()

    # ------------------------------------------------------------------ retention and erasure
    def purge(self, now: datetime) -> None:
        """Expire drafts, remove every text whose time is over (in any state), delete old rows. A
        reply whose outcome is open keeps its rows until it is settled: they are what finds the
        message, and what stops a second one."""
        times = {
            "now": _iso(now),
            "old": _iso(now - timedelta(days=self.retention_days)),
            "open": _OPEN_STATES,
        }
        with self._transaction() as conn:
            conn.execute(
                "UPDATE reply_drafts SET state = 'EXPIRED', updated_at = :now "
                "WHERE state = 'PREPARED' AND expires_at <= :now",
                times,
            )
            removed = conn.execute(
                "UPDATE reply_drafts SET text = NULL WHERE text IS NOT NULL AND expires_at <= :now",
                times,
            ).rowcount
            conn.execute(
                "DELETE FROM reply_approvals WHERE expires_at <= :old "
                "AND reply_id NOT IN (SELECT reply_id FROM reply_drafts "
                "WHERE state IN (SELECT value FROM json_each(:open)))",
                times,
            )
            conn.execute(
                "DELETE FROM reply_drafts WHERE updated_at <= :old "
                "AND reply_id NOT IN (SELECT reply_id FROM reply_drafts "
                "WHERE state IN (SELECT value FROM json_each(:open)))",
                times,
            )
            conn.execute("DELETE FROM own_note_versions WHERE recorded_at <= :old", times)
            conn.execute("DELETE FROM reply_refusals WHERE recorded_at <= :old", times)
        if removed:
            self._clear_log()

    def delete_subject(self, tenant_id: str, subject_ref: str, *, confirm: bool) -> int:
        """Everything stored for one customer (GDPR): the tickets of their drafts, and our own
        notes on their tickets. Returns the number of rows; without ``confirm`` they are only
        counted. Refused while the outcome of one of their replies is open."""
        who = {"tenant": tenant_id, "subject": self.hashed(subject_ref), "open": _OPEN_STATES}
        tickets = (
            "SELECT DISTINCT ticket_id FROM reply_drafts "
            "WHERE tenant_id = :tenant AND subject_hash = :subject"
        )
        rows = 0
        with self._transaction() as conn:
            busy = conn.execute(
                "SELECT 1 FROM reply_drafts WHERE tenant_id = :tenant "  # noqa: S608
                f"AND ticket_id IN ({tickets}) "
                "AND state IN (SELECT value FROM json_each(:open))",
                who,
            ).fetchone()
            if confirm and busy is not None:
                raise ReplyRefused("reply_unsettled")
            tables = ("own_note_versions", "reply_refusals", "reply_approvals", "reply_drafts")
            for table in tables:  # drafts last
                also = "OR subject_hash = :subject" if table != "reply_approvals" else ""
                where = (
                    f"FROM {table} WHERE tenant_id = :tenant "  # noqa: S608 - constants only
                    f"AND (ticket_id IN ({tickets}) {also})"
                )
                rows += conn.execute(f"SELECT COUNT(*) {where}", who).fetchone()[0]
                if confirm:
                    conn.execute(f"DELETE {where}", who)
        if confirm:
            self._clear_log()
        return rows

    # ------------------------------------------------------------------ drafts
    def add(self, draft: Draft) -> None:
        self._insert("reply_drafts", draft)

    def draft(self, tenant_id: str, reply_id: str) -> Draft | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reply_drafts WHERE tenant_id = ? AND reply_id = ?",
                (tenant_id, reply_id),
            ).fetchone()
        return None if row is None else Draft(**_values(row))

    def drafts(self, tenant_id: str, ticket_id: str | None = None) -> list[Draft]:
        """Newest first."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reply_drafts WHERE tenant_id = :tenant "
                "AND (:ticket IS NULL OR ticket_id = :ticket) ORDER BY created_at DESC, reply_id",
                {"tenant": tenant_id, "ticket": ticket_id},
            ).fetchall()
        return [Draft(**_values(row)) for row in rows]

    def record_refusal(
        self, tenant_id: str, ticket_id: str, requester_ref: str | None, now: datetime
    ) -> None:
        subject = self.hashed(requester_ref) if requester_ref else None
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO reply_refusals (tenant_id, ticket_id, subject_hash, recorded_at) "
                "VALUES (?, ?, ?, ?)",
                (tenant_id, ticket_id, subject, _iso(now)),
            )

    def other_drafts(self, draft: Draft, since: datetime) -> tuple[Counts, Counts]:
        """Besides ``draft``: the counts for its ticket, and for all tickets from ``since`` on."""
        who = {"tenant": draft.tenant_id, "reply": draft.reply_id}
        ticket = self._counts({**who, "ticket": draft.ticket_id, "since": ""})
        return ticket, self._counts({**who, "ticket": None, "since": _iso(since)})

    def _counts(self, who: dict[str, str | None]) -> Counts:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT (SELECT COUNT(*) FROM reply_refusals WHERE tenant_id = :tenant "
                "AND (:ticket IS NULL OR ticket_id = :ticket) AND recorded_at >= :since), "
                "(SELECT COUNT(*) FROM reply_drafts WHERE tenant_id = :tenant "
                "AND (:ticket IS NULL OR ticket_id = :ticket) AND created_at >= :since "
                "AND reply_id <> :reply AND doubts <> '[]')",
                who,
            ).fetchone()
        return Counts(int(row[0]), int(row[1]))

    def settle(
        self, draft: Draft, outcome: Outcome, from_: Collection[ReplyState], now: datetime
    ) -> Draft:
        """Move the draft to the outcome's state if it is in ``from_``; a finished draft loses
        its text. Returns the draft as it now is."""
        keep = outcome.state in (ReplyState.PREPARED, *UNSETTLED)
        with self._connect() as conn:
            conn.execute(
                "UPDATE reply_drafts SET state = :to, "
                "reason = CASE WHEN state = :to THEN COALESCE(:reason, reason) ELSE :reason END, "
                "updated_at = :now, "
                "message_ref = COALESCE(:message, message_ref), "
                "delivery = COALESCE(:delivery, delivery), "
                "text = CASE WHEN :keep THEN text ELSE NULL END "
                "WHERE tenant_id = :tenant AND reply_id = :reply "
                "AND state IN (SELECT value FROM json_each(:from))",
                {
                    "to": str(outcome.state),
                    "reason": outcome.reason,
                    "now": _iso(now),
                    "message": outcome.message_ref,
                    "delivery": outcome.delivery,
                    "keep": keep,
                    "tenant": draft.tenant_id,
                    "reply": draft.reply_id,
                    "from": json.dumps([str(s) for s in from_]),
                },
            )
        if not keep:
            self._clear_log()
        current = self.draft(draft.tenant_id, draft.reply_id)
        if current is None:  # erased by another process; never an unsettled one
            raise ReplyRefused("unknown_reply")
        return current

    # ------------------------------------------------------------------ approvals
    def add_approval(self, approval: Approval) -> None:
        self._insert("reply_approvals", approval)

    def approval(self, tenant_id: str, approval_id: str) -> Approval | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reply_approvals WHERE tenant_id = ? AND approval_id = ?",
                (tenant_id, approval_id),
            ).fetchone()
        return None if row is None else _approval(row)

    def approval_shown(self, draft: Draft) -> Approval | None:
        """For the status: the approval that was used, not a newer one that never was. While the
        reply waits for approval, and in a store from before that column, the newest one."""
        if draft.approval_id and draft.state != ReplyState.PREPARED:
            return self.approval(draft.tenant_id, draft.approval_id)
        return self.last_approval(draft.tenant_id, draft.reply_id)

    def last_approval(self, tenant_id: str, reply_id: str) -> Approval | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM reply_approvals WHERE tenant_id = ? AND reply_id = ? "
                "ORDER BY issued_at DESC LIMIT 1",
                (tenant_id, reply_id),
            ).fetchone()
        return None if row is None else _approval(row)

    def void(self, approval: Approval) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE reply_approvals SET used = 1 WHERE approval_id = ?", (approval.approval_id,)
            )

    def consume(self, approval: Approval, now: datetime) -> None:
        """Use the approval up and mark the draft SENDING, in one transaction, before anything is
        sent. Refused when either changed, or another reply on the ticket is not settled yet."""
        ticket = (approval.tenant_id, approval.ticket_id, _OPEN_STATES)
        moved = (
            _iso(now),
            approval.approval_id,
            approval.tenant_id,
            approval.reply_id,
            approval.text_hash,
        )
        with self._transaction() as conn:
            busy = conn.execute(
                "SELECT 1 FROM reply_drafts WHERE tenant_id = ? AND ticket_id = ? "
                "AND state IN (SELECT value FROM json_each(?))",
                ticket,
            ).fetchone()
            if busy is not None:
                raise ReplyRefused("another_reply_unsettled")
            _exactly_one(
                conn.execute(
                    "UPDATE reply_approvals SET used = 1 WHERE approval_id = ? AND used = 0",
                    (approval.approval_id,),
                ),
                "approval_already_used",
            )
            _exactly_one(
                conn.execute(
                    "UPDATE reply_drafts SET state = 'SENDING', updated_at = ?, approval_id = ? "
                    "WHERE tenant_id = ? AND reply_id = ? AND text_hash = ? "
                    "AND state = 'PREPARED'",
                    moved,
                ),
                "reply_not_prepared",
            )

    # ------------------------------------------------------------------ own notes
    def record_own_note(self, tenant_id: str, ticket_id: str, note: OwnNote) -> None:
        subject = self.hashed(note.requester_ref) if note.requester_ref else None
        moved = (note.before, note.after, note.ref, _iso(note.recorded_at))
        values = (tenant_id, ticket_id, *moved, subject)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO own_note_versions "
                "(tenant_id, ticket_id, before, after, note_ref, recorded_at, subject_hash) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                values,
            )

    def own_notes(self, tenant_id: str, ticket_id: str) -> tuple[str, ...]:
        """Ids of the notes this installation wrote on the ticket."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT note_ref FROM own_note_versions WHERE tenant_id = ? AND ticket_id = ? "
                "ORDER BY note_ref",
                (tenant_id, ticket_id),
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def after_own_notes(self, tenant_id: str, ticket_id: str, before: str) -> tuple[str, ...]:
        """``before``, then every version reached from it only through notes recorded here."""
        with self._connect() as conn:
            rows = conn.execute(
                "WITH RECURSIVE reached(version) AS (SELECT :before UNION "
                "SELECT n.after FROM own_note_versions n JOIN reached r ON n.before = r.version "
                "WHERE n.tenant_id = :tenant AND n.ticket_id = :ticket) "
                "SELECT version FROM reached",
                {"before": before, "tenant": tenant_id, "ticket": ticket_id},
            ).fetchall()
        return tuple(str(row[0]) for row in rows)


def _exactly_one(cursor: sqlite3.Cursor, reason: str) -> None:
    if cursor.rowcount != 1:
        raise ReplyRefused(reason)
