"""Proposed ticket changes and their approvals, in a SQLite file of their own.

Ids only: no name, no text of the ticket. State changes are conditional updates, so two processes
can never both use one approval.
"""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from ..file_version import check_file_version
from ..reliability.audit_trail import AuditTrailWriter
from ..replies.models import ReplyRefused
from .config import ChangesConfig
from .models import UNSETTLED, ChangeApproval, ChangeDraft, Changes, ChangeState, as_json

DECISION_TYPE = "ticket_change"
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS ticket_changes (
        change_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, ticket_id TEXT NOT NULL,
        changes TEXT NOT NULL, version_token TEXT NOT NULL, warnings TEXT NOT NULL,
        state TEXT NOT NULL, reason TEXT, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
        updated_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS change_approvals (
        approval_id TEXT PRIMARY KEY, change_id TEXT NOT NULL, tenant_id TEXT NOT NULL,
        ticket_id TEXT NOT NULL, changes TEXT NOT NULL, version_token TEXT NOT NULL,
        approver_id TEXT NOT NULL, test_target INTEGER NOT NULL,
        system_id TEXT NOT NULL, issued_at TEXT NOT NULL,
        expires_at TEXT NOT NULL, mac TEXT NOT NULL, used INTEGER NOT NULL DEFAULT 0)""",
)
_TIMES = ("created_at", "expires_at", "updated_at", "issued_at")
_OPEN = ", ".join(f"'{state}'" for state in UNSETTLED)


def _to_sql(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if isinstance(value, ChangeState) else value


def _values(row: sqlite3.Row) -> dict[str, Any]:
    found = dict(row)
    found |= {n: datetime.fromisoformat(found[n]) for n in _TIMES if n in found}
    if "state" in found:
        found["state"] = ChangeState(found["state"])
    return found


@dataclass(frozen=True)
class Outcome:
    """What a settled (or still open) change is recorded with."""

    state: ChangeState
    reason: str | None = None


#: See ``check_file_version``.
FILE_VERSION = 1


class ChangeStore:
    def __init__(self, path: Path, retention_days: int = 30) -> None:
        self.path = path
        self.retention_days = retention_days
        with self._transaction() as conn:
            check_file_version(conn, path, "ticket_changes", FILE_VERSION)
            for statement in _SCHEMA:
                conn.execute(statement)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(change_approvals)")}
            if "system_id" not in columns:  # an older file; an approval without it is not valid
                conn.execute(
                    "ALTER TABLE change_approvals ADD COLUMN system_id TEXT NOT NULL DEFAULT ''"
                )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def purge(self, now: datetime) -> None:
        """Expire proposals and delete old rows. An open outcome stays until it is settled."""
        old = (now - timedelta(days=self.retention_days)).isoformat()
        with self._transaction() as conn:
            conn.execute(
                "UPDATE ticket_changes SET state = 'EXPIRED', updated_at = :now "
                "WHERE state = 'PREPARED' AND expires_at <= :now",
                {"now": now.isoformat()},
            )
            conn.execute(
                f"DELETE FROM ticket_changes WHERE updated_at <= ? AND state NOT IN ({_OPEN})",  # noqa: S608
                (old,),
            )
            conn.execute(
                "DELETE FROM change_approvals WHERE change_id NOT IN "
                "(SELECT change_id FROM ticket_changes)"
            )

    def _insert(self, conn: sqlite3.Connection, table: str, record: Any) -> None:
        values = {name: _to_sql(value) for name, value in asdict(record).items()}
        marks = ", ".join(f":{name}" for name in values)  # names are constants of this package
        conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", values)  # noqa: S608

    def propose(self, draft: ChangeDraft) -> list[ChangeDraft]:
        """One proposal waits per ticket: a new one replaces it. Returns what was replaced. Refused
        while the outcome of a change is open."""
        where = "FROM ticket_changes WHERE tenant_id = ? AND ticket_id = ? AND state"
        ticket = (draft.tenant_id, draft.ticket_id)
        with self._transaction() as conn:
            if conn.execute(f"SELECT 1 {where} IN ({_OPEN})", ticket).fetchone():  # noqa: S608
                raise ReplyRefused("another_change_unsettled")
            rows = conn.execute(f"SELECT * {where} = 'PREPARED'", ticket).fetchall()  # noqa: S608
            conn.execute(
                "UPDATE ticket_changes SET state = 'CANCELLED', reason = 'replaced', "
                "updated_at = ? WHERE tenant_id = ? AND ticket_id = ? AND state = 'PREPARED'",
                (draft.created_at.isoformat(), *ticket),
            )
            self._insert(conn, "ticket_changes", draft)
        return [ChangeDraft(**_values(row)) for row in rows]

    def draft(self, tenant_id: str, change_id: str) -> ChangeDraft | None:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM ticket_changes WHERE tenant_id = ? AND change_id = ?",
                (tenant_id, change_id),
            ).fetchone()
        return None if row is None else ChangeDraft(**_values(row))

    def drafts(self, tenant_id: str, ticket_id: str | None = None) -> list[ChangeDraft]:
        """Newest first."""
        with self._transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM ticket_changes WHERE tenant_id = :tenant "
                "AND (:ticket IS NULL OR ticket_id = :ticket) ORDER BY created_at DESC, change_id",
                {"tenant": tenant_id, "ticket": ticket_id},
            ).fetchall()
        return [ChangeDraft(**_values(row)) for row in rows]

    def settle(
        self,
        draft: ChangeDraft,
        outcome: Outcome,
        from_: Collection[ChangeState],
        now: datetime,
    ) -> bool:
        """``False``: it was not in ``from_``, another process was first."""
        marks = ", ".join("?" for _ in from_)
        with self._transaction() as conn:
            done = conn.execute(
                "UPDATE ticket_changes SET state = ?, reason = ?, updated_at = ? "  # noqa: S608
                f"WHERE tenant_id = ? AND change_id = ? AND state IN ({marks})",
                (
                    str(outcome.state),
                    outcome.reason,
                    now.isoformat(),
                    draft.tenant_id,
                    draft.change_id,
                    *map(str, from_),
                ),
            )
            return done.rowcount == 1

    def add_approval(self, approval: ChangeApproval) -> None:
        with self._transaction() as conn:
            self._insert(conn, "change_approvals", approval)

    def approval(self, tenant_id: str, approval_id: str) -> ChangeApproval | None:
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM change_approvals WHERE tenant_id = ? AND approval_id = ?",
                (tenant_id, approval_id),
            ).fetchone()
        if row is None:
            return None
        found = _values(row)
        if found.keys() - ChangeApproval.__dataclass_fields__.keys():  # it may limit the approval
            raise ReplyRefused("approval_from_newer_version")
        flags = {name: bool(found[name]) for name in ("used", "test_target")}
        return ChangeApproval(**{**found, **flags})

    def void(self, approval: ChangeApproval) -> None:
        with self._transaction() as conn:
            conn.execute(
                "UPDATE change_approvals SET used = 1 WHERE approval_id = ?",
                (approval.approval_id,),
            )

    def consume(self, approval: ChangeApproval, now: datetime) -> None:
        """Use the approval up and mark the change APPLYING, in one transaction, before anything
        is sent. Refused when either changed, or another change of the ticket is open."""
        a = approval
        with self._transaction() as conn:
            busy = conn.execute(
                "SELECT 1 FROM ticket_changes WHERE tenant_id = ? AND ticket_id = ? "  # noqa: S608
                f"AND state IN ({_OPEN})",
                (a.tenant_id, a.ticket_id),
            ).fetchone()
            if busy is not None:
                raise ReplyRefused("another_change_unsettled")
            used = conn.execute(
                "UPDATE change_approvals SET used = 1 WHERE approval_id = ? AND used = 0 "
                "AND expires_at > ?",
                (a.approval_id, now.isoformat()),
            )
            if used.rowcount != 1:
                raise ReplyRefused("approval_already_used")
            moved = conn.execute(
                "UPDATE ticket_changes SET state = 'APPLYING', reason = NULL, updated_at = ? "
                "WHERE change_id = ? AND tenant_id = ? AND ticket_id = ? AND changes = ? "
                "AND state = 'PREPARED'",
                (now.isoformat(), a.change_id, a.tenant_id, a.ticket_id, a.changes),
            )
            if moved.rowcount != 1:
                raise ReplyRefused("change_not_prepared")


class ChangeRecords:
    """The store and the audit trail of one tenant."""

    def __init__(
        self,
        store: ChangeStore,
        audit: AuditTrailWriter,
        tenant_id: str,
        now: Callable[[], datetime],
    ) -> None:
        self.store = store
        self.audit = audit
        self.tenant_id = tenant_id
        self.now = now

    def draft(self, change_id: str) -> ChangeDraft:
        self.store.purge(self.now())
        found = self.store.draft(self.tenant_id, change_id)
        if found is None:
            raise ReplyRefused("unknown_change")
        return found

    def drafts(self, ticket_id: str | None = None) -> list[ChangeDraft]:
        self.store.purge(self.now())
        return self.store.drafts(self.tenant_id, ticket_id)

    def record(self, draft: ChangeDraft, action: str, **extra: object) -> None:
        """Ids, field names and hashes only: the new person's id is not in it, nor a name."""
        record = {
            "ticket_id": draft.ticket_id,
            "correlation_id": draft.change_id,
            "action": action,
            "status": str(draft.state),
            "content_hash": draft.content_hash,
            "flags": draft.fields,
            **{name: value for name, value in extra.items() if value is not None},
        }
        self.audit.append(self.tenant_id, DECISION_TYPE, record)


class ChangeDesk:
    """Stores a proposal. It cannot approve or apply one."""

    def __init__(self, records: ChangeRecords, config: ChangesConfig) -> None:
        self.records = records
        self.config = config

    def propose(
        self, ticket_id: str, version_token: str, changes: Changes, warnings: Sequence[str]
    ) -> ChangeDraft:
        """The same proposal for the same ticket version is stored once."""
        now, content = self.records.now(), as_json(changes)
        for old in self.records.drafts(ticket_id):
            same = (old.changes, old.version_token) == (content, version_token)
            if same and old.state == ChangeState.PREPARED:
                return old
        draft = ChangeDraft(
            change_id=f"change_{uuid.uuid4().hex}",
            tenant_id=self.records.tenant_id,
            ticket_id=ticket_id,
            changes=content,
            version_token=version_token,
            warnings=", ".join(dict.fromkeys(warnings)),
            state=ChangeState.PREPARED,
            created_at=now,
            expires_at=now + timedelta(seconds=self.config.draft_ttl_sec),
            updated_at=now,
        )
        self.records.record(draft, "change_prepared", reasons=list(dict.fromkeys(warnings)) or None)
        self.records.store.propose(draft)
        return draft
