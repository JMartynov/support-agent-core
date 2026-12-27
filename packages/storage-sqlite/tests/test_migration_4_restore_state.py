"""Migration 004 (G-09): an old database gets the table for the state after a restore."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from saf_storage_sqlite import Database, engine, init_db


def _state(db: Database) -> tuple[object, ...]:
    conn = db.connect()
    try:
        (row,) = conn.execute("SELECT last_write, restored_at FROM restore_state").fetchall()
        return tuple(row)
    finally:
        conn.close()


def test_a_database_of_version_3_is_upgraded_and_keeps_its_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "saf.db"
    with monkeypatch.context() as old:
        old.setattr(engine, "MIGRATIONS", engine.MIGRATIONS[:3])
        db = init_db(path)
    conn = db.connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    conn.execute(
        "INSERT INTO execution_ledger (tenant_id, idempotency_key, step_index, payload_hash, "
        "correlation_id, status, created_at, updated_at) "
        "VALUES ('t', 'k', 0, 'h', 'saf-1', 'SUCCEEDED', 'x', 'x')"
    )
    conn.close()
    upgraded = init_db(path)
    assert _state(upgraded) == (None, None)  # nothing is known yet: that is no "all is well"
    conn = upgraded.connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == engine.SCHEMA_VERSION
    assert conn.execute("SELECT correlation_id FROM execution_ledger").fetchone()[0] == "saf-1"
    conn.close()


def test_there_is_exactly_one_state(tmp_path: Path) -> None:
    conn = init_db(tmp_path / "saf.db").connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO restore_state (id) VALUES (2)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM restore_state")
    conn.close()
