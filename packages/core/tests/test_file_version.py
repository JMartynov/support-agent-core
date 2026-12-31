"""An older program refuses the file of a newer one and changes nothing in it."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from saf_adapter_sdk import AdapterConfigError
from saf_core.changes import store as changes
from saf_core.human_cases import store as cases
from saf_core.picture_release import store as pictures
from saf_core.replies import store as replies
from saf_storage_sqlite import init_db
from saf_storage_sqlite.engine import SCHEMA_VERSION

STORES: list[tuple[Callable[[Path], Any], int]] = [
    (replies.ReplyStore, replies.FILE_VERSION),
    (changes.ChangeStore, changes.FILE_VERSION),
    (lambda path: cases.CaseStore(path, "t"), cases.FILE_VERSION),
    (pictures.ReleaseStore, pictures.FILE_VERSION),
]


def _version(path: Path, new: int | None = None) -> int:
    with closing(sqlite3.connect(path)) as conn:
        if new is not None:
            conn.execute("UPDATE saf_store_versions SET version = ?", (new,))
            conn.commit()
        return int(conn.execute("SELECT version FROM saf_store_versions").fetchone()[0])


def _tables(path: Path) -> list[Any]:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()


@pytest.mark.parametrize(("opened", "known"), STORES)
def test_a_newer_file_is_refused_unchanged(
    tmp_path: Path, opened: Callable[[Path], Any], known: int
) -> None:
    path = tmp_path / "file.sqlite"
    opened(path)
    assert _version(path) == known
    _version(path, known + 1)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE of_the_newer_program (id TEXT)")
    before = _tables(path)
    with pytest.raises(AdapterConfigError) as refused:
        opened(path)
    assert f"file version {known + 1}" in str(refused.value)
    assert "newer program" in str(refused.value) and str(tmp_path) not in str(refused.value)
    assert (_version(path), _tables(path)) == (known + 1, before)


@pytest.mark.parametrize(("opened", "known"), STORES)
def test_a_file_without_a_number_still_opens(
    tmp_path: Path, opened: Callable[[Path], Any], known: int
) -> None:
    path = tmp_path / "file.sqlite"
    opened(path)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("DROP TABLE saf_store_versions")
    opened(path)
    assert _version(path) == known


@pytest.mark.parametrize("main_first", [True, False])
def test_all_stores_and_the_main_database_can_share_one_file(
    tmp_path: Path, main_first: bool
) -> None:
    """The main database counts its migrations in ``user_version``: a store must not touch it."""
    path = tmp_path / "file.sqlite"
    steps: list[Callable[[Path], Any]] = [init_db, *(opened for opened, _ in STORES)]
    for opened in [*(steps if main_first else reversed(steps)), *steps]:
        opened(path)
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        rows = conn.execute("SELECT COUNT(*) FROM saf_store_versions").fetchone()
    assert rows[0] == len(STORES)
