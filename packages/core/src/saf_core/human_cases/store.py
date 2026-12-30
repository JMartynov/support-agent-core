"""The cases in their own SQLite file: ids, reasons and times.

One row for each case, also when it comes back. A case has a ``source``:

- ``check``: ``saf-cli health`` finds it in the records. It ends when it is settled there.
- ``run``: only the run knew it, for example a ticket that could not be read. A person closes it.

``notice`` says whether a person was told. ``SENDING`` is stored before the message leaves: when the
program stops there, it looks for the message later and never sends it a second time.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from ..file_version import check_file_version

Source = Literal["check", "run"]
Notice = Literal["NONE", "SENDING", "TOLD"]
#: A message that was refused is tried again in the next runs, but not for ever.
MOST_ATTEMPTS = 3
TABLE = "human_cases"
#: ``health`` leaves these out while somebody looks at them, so they can come back unchanged.
_SAME_AGAIN = "('unclear_reply', 'unclear_change')"
_NEW_ROUND = f"(closed_at IS NOT NULL AND reason NOT IN {_SAME_AGAIN})"
_SCHEMA = f"""CREATE TABLE IF NOT EXISTS {TABLE} (
    tenant_id TEXT NOT NULL, case_id TEXT NOT NULL, ticket_id TEXT, reason TEXT NOT NULL,
    source TEXT NOT NULL, round INTEGER NOT NULL DEFAULT 1, opened_at TEXT NOT NULL,
    closed_at TEXT, taken_by TEXT, taken_at TEXT,
    notice TEXT NOT NULL DEFAULT 'NONE', attempts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tenant_id, case_id))"""


@dataclass(frozen=True)
class NewCase:
    case_id: str
    ticket_id: str | None
    reason: str


@dataclass(frozen=True)
class Case:
    case_id: str
    ticket_id: str | None
    reason: str
    source: Source
    #: Counts how often it was over and happened again. Each round is told once.
    round: int
    opened_at: str
    closed_at: str | None
    taken_by: str | None
    taken_at: str | None
    notice: Notice
    attempts: int


_NAMES = tuple(f.name for f in fields(Case))


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


#: See ``check_file_version``.
FILE_VERSION = 1


class CaseStore:
    def __init__(self, path: Path, tenant_id: str) -> None:
        self.path, self.tenant_id = path, tenant_id
        with self._transaction() as conn:
            check_file_version(conn, path, "open_cases", FILE_VERSION)
            conn.execute(_SCHEMA)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def open(self, new: NewCase, source: Source, now: datetime) -> bool:
        """``False``: it is open already. One that was over and happens again starts a new round."""
        row = {"tenant": self.tenant_id, "source": source, "now": _iso(now), **vars(new)}
        with self._transaction() as conn:
            before = conn.execute(
                f"SELECT closed_at FROM {TABLE} WHERE tenant_id = :tenant AND case_id = :case_id",  # noqa: S608
                row,
            ).fetchone()
            conn.execute(
                f"""INSERT INTO {TABLE} (tenant_id, case_id, ticket_id, reason, source, opened_at)
                VALUES (:tenant, :case_id, :ticket_id, :reason, :source, :now)
                ON CONFLICT (tenant_id, case_id) DO UPDATE SET
                    ticket_id = COALESCE(excluded.ticket_id, ticket_id), reason = excluded.reason,
                    round = round + {_NEW_ROUND},
                    notice = IIF({_NEW_ROUND}, 'NONE', notice),
                    attempts = IIF({_NEW_ROUND}, 0, attempts),
                    opened_at = IIF(closed_at IS NULL, opened_at, excluded.opened_at),
                    taken_by = IIF(closed_at IS NULL, taken_by, NULL),
                    taken_at = IIF(closed_at IS NULL, taken_at, NULL),
                    closed_at = NULL""",  # noqa: S608 - a constant of this file
                row,
            )
        return before is None or before["closed_at"] is not None

    def open_cases(self) -> list[Case]:
        """Oldest first."""
        with self._transaction() as conn:
            rows = conn.execute(
                f"SELECT * FROM {TABLE} WHERE tenant_id = ? AND closed_at IS NULL "  # noqa: S608
                "ORDER BY opened_at, case_id",
                (self.tenant_id,),
            ).fetchall()
        return [Case(**{name: row[name] for name in _NAMES}) for row in rows]

    def find(self, case_id: str) -> Case | None:
        """An open case."""
        return next((case for case in self.open_cases() if case.case_id == case_id), None)

    def _change(self, case_id: str, change: str, only_if: str, values: tuple[object, ...]) -> bool:
        """``change`` and ``only_if`` are constants of this class."""
        with self._transaction() as conn:
            done = conn.execute(
                f"UPDATE {TABLE} SET {change} WHERE tenant_id = ? AND case_id = ? "  # noqa: S608
                f"AND closed_at IS NULL AND {only_if}",
                (*values, self.tenant_id, case_id),
            )
        return done.rowcount == 1

    def close(self, case_id: str, now: datetime) -> bool:
        return self._change(case_id, "closed_at = ?", "1", (_iso(now),))

    def close_settled(self, still_open: Collection[str], now: datetime) -> list[str]:
        """The cases that are over in the records."""
        gone = [c.case_id for c in self.open_cases() if c.source == "check"]
        return [name for name in gone if name not in still_open and self.close(name, now)]

    def take(self, case_id: str, staff_id: str, now: datetime) -> bool:
        """``False``: somebody has it already, or it is closed."""
        change = "taken_by = ?, taken_at = ?"
        return self._change(case_id, change, "taken_by IS NULL", (staff_id, _iso(now)))

    def begin_notice(self, case: Case) -> bool:
        """Only one of two programs that run at the same time may send it."""
        change = "notice = 'SENDING', attempts = attempts + 1"
        only_if = f"notice = 'NONE' AND attempts < {MOST_ATTEMPTS}"
        return self._change(case.case_id, change, only_if, ())

    def end_notice(self, case: Case, notice: Notice) -> None:
        self._change(case.case_id, "notice = ?", "notice <> 'TOLD'", (notice,))

    def purge(self, retention_days: int, now: datetime) -> None:
        old = _iso(now - timedelta(days=retention_days))
        with self._transaction() as conn:
            conn.execute(f"DELETE FROM {TABLE} WHERE closed_at <= ?", (old,))  # noqa: S608
