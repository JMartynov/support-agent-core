"""Is this database an older copy? (G-09, safe restore)

A restored backup does not know what was written after it was made, and it does not know that it is
a backup. So each write that is about to be sent gets a new random mark, in the database and in a
small file next to it (``<database>.last-write``). An older copy of the database holds an older
mark, and the two differ.

The safe side is the default: a missing or unreadable file and a database without a mark count as
restored too, also at the very first start. That costs one more look at a ticket before its first
note (``gateway.own_notes``), and only for messages from before that time.

What this cannot see: a restore of the whole folder or computer brings back the file as well.
Delete the file then (docs/runbook.md, section 7).

Another program, for example a virus scanner, can hold the file for a moment. That is waited for. If
it takes longer, the error stops the write: a file that cannot be read is no sign of a restore.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import sleep

from saf_storage_sqlite import Database

log = logging.getLogger(__name__)

SUFFIX = ".last-write"
#: The clocks of the helpdesk and of this computer may differ by this much.
MARGIN = timedelta(hours=1)
#: Seconds between the tries to open a file that another program holds.
_WAITS = (0.02, 0.05, 0.1, 0.2, 0.4)


class RestoreState:
    def __init__(self, db: Database, clock: Callable[[], datetime]) -> None:
        self._db = db
        self._clock = clock
        real = db.path.resolve()  # one file, whatever name of the database is used
        self.file = real.with_name(real.name + SUFFIX)

    def before_write(self) -> None:
        """Right before something is sent. Looks for a restore first: the new mark hides it."""
        with self._locked() as conn:
            self._notice(conn)
            self._mark(conn)

    def restored_at(self) -> datetime:
        """When this database was last found to be new, restored or of unknown origin."""
        with self._locked() as conn:
            return self._notice(conn)

    def may_have_forgotten(self, message_at: datetime) -> bool:
        """Whether a note about a message of this time may exist without being known here."""
        return message_at <= self.restored_at() + MARGIN

    def _notice(self, conn: sqlite3.Connection) -> datetime:
        row = conn.execute("SELECT last_write, restored_at FROM restore_state").fetchone()
        if row["restored_at"] is not None and row["last_write"] == self._file_mark():
            return datetime.fromisoformat(row["restored_at"])
        now = self._clock().astimezone(UTC)
        log.warning("the database is new or was restored: earlier notes are looked for first")
        conn.execute("UPDATE restore_state SET restored_at = ?", (now.isoformat(),))
        self._mark(conn)
        return now

    def _mark(self, conn: sqlite3.Connection) -> None:
        """The file first. If the process ends in between, the two differ: the safe side."""
        mark = uuid.uuid4().hex
        conn.execute("UPDATE restore_state SET last_write = ?", (mark,))
        _overwrite(self.file, mark)

    def _file_mark(self) -> str | None:
        try:
            with os.fdopen(_opened(self.file, os.O_RDONLY), "rb") as found:
                return found.read(100).decode("ascii").strip()
        except PermissionError:
            raise
        except (OSError, UnicodeDecodeError):
            return None

    @contextmanager
    def _locked(self) -> Iterator[sqlite3.Connection]:
        """The write lock of the database also protects the file from other processes."""
        with closing(self._db.connect("ledger")) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")


def _opened(file: Path, flags: int) -> int:
    for wait in _WAITS:
        try:
            return os.open(file, flags, 0o600)
        except PermissionError:
            sleep(wait)
    return os.open(file, flags, 0o600)


def _overwrite(file: Path, mark: str) -> None:
    """In place and always of the same length: on Windows another process may have it open."""
    with os.fdopen(_opened(file, os.O_WRONLY | os.O_CREAT), "wb") as out:
        out.write(f"{mark}\n".encode("ascii"))
        out.flush()
        os.fsync(out.fileno())
