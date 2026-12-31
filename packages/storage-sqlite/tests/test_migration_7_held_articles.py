"""Migration 007: an old database gets the list of articles that wait for a person."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from saf_storage_sqlite import engine, init_db

ROW = "INSERT INTO held_articles VALUES ('t', 'a', 'h', 'public', NULL, ?, '2026-01-01', NULL)"


def test_an_old_database_gets_the_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "saf.db"
    with monkeypatch.context() as old:
        old.setattr(engine, "MIGRATIONS", engine.MIGRATIONS[:6])
        init_db(path)
    conn = init_db(path).connect()
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == engine.SCHEMA_VERSION
        assert conn.execute("SELECT COUNT(*) FROM held_articles").fetchone()[0] == 0
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(ROW, ("approved",))
        conn.execute(ROW, ("held",))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(ROW, ("cleared",))
    finally:
        conn.close()
