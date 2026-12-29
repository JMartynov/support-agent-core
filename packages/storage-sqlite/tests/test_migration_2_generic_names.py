"""A database from before the generic names keeps its data, its search and its audit chain."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from saf_storage_sqlite import (
    TABLES,
    NewerDatabaseError,
    append_decision,
    engine,
    init_db,
    search_knowledge,
    upsert_knowledge_chunk,
    verify_hash_chain,
)
from saf_storage_sqlite.engine import SCHEMA_VERSION, Database

LOCAL_FS = lambda _p: "ext4"  # noqa: E731
QUERIES = ("kerberos", "proxy", "cache", "deleted")
OLD_FLAG = "discovery_call_candidate"
NEW_KIND = {"faq": "article", "canned": "template"}


def _open(path: Path) -> Database:
    return init_db(path, fs_type_detector=LOCAL_FS)


def _chunk(chunk_id: str, kind: str, title: str, body: str) -> dict[str, Any]:
    return {
        "chunk_id": chunk_id,
        "source_type": kind,
        "title": title,
        "body": body,
        "visibility": "public",
        "status": "active",
        "language": "en",
        "source_updated_at": "2026-01-01T00:00:00+00:00",
    }


@pytest.fixture
def old(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Written with the schema of version 1."""
    path = tmp_path / "saf.db"
    with monkeypatch.context() as patch:
        patch.setattr(engine, "MIGRATIONS", engine.MIGRATIONS[:1])
        db = _open(path)
    conn = db.connect("ledger")
    upsert_knowledge_chunk(conn, "t", _chunk("a", "faq", "Kerberos login", "Install the cache"))
    upsert_knowledge_chunk(conn, "t", _chunk("gone", "faq", "A deleted one", "zzz"))
    upsert_knowledge_chunk(conn, "t", _chunk("b", "canned", "Proxy answer", "Set the proxy"))
    upsert_knowledge_chunk(conn, "t", _chunk("c", "approved_solution", "Old cache", "Clear it"))
    conn.execute("DELETE FROM knowledge_chunks WHERE chunk_id = 'gone'")
    conn.execute(
        "INSERT INTO ticket_shadow (tenant_id, ticket_id, department_ref) VALUES ('t', '1', '7')"
    )
    _decide(conn, OLD_FLAG)
    conn.close()
    return path


def _decide(conn: sqlite3.Connection, flag: str) -> None:
    append_decision(conn, tenant_id="t", decision_type="triage", decision={"flags": [flag]})


def _found(conn: sqlite3.Connection) -> dict[str, list[str]]:
    return {q: [r["chunk_id"] for r in search_knowledge(conn, "t", q, [])] for q in QUERIES}


def _rows(conn: sqlite3.Connection) -> list[tuple[Any, ...]]:
    query = "SELECT id, chunk_id, source_type, source_hash FROM knowledge_chunks ORDER BY id"
    return [tuple(row) for row in conn.execute(query)]


def _check_index(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO knowledge_fts (knowledge_fts, rank) VALUES ('integrity-check', 1)")
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_knowledge_keeps_its_ids_and_its_search_results(old: Path) -> None:
    before = Database(old).connect()
    rows, found = _rows(before), _found(before)
    before.close()
    conn = _open(old).connect()
    renamed = [(i, chunk, NEW_KIND.get(kind, kind), sha) for i, chunk, kind, sha in rows]
    assert _rows(conn) == renamed and _found(conn) == found
    assert found["kerberos"] == ["a"] and found["deleted"] == []
    _check_index(conn)


def _fill_table(conn: sqlite3.Connection, table: str) -> None:
    """Three rows with a value in every column that takes one, the old words among them."""
    names = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
    flags = {"degraded_mode", "audit_sample_flag", *(c for c in names if c.startswith("is_"))}
    for n in range(3):
        special = {
            **dict.fromkeys(flags, n % 2),
            "id": 10 + n,
            "status": "SUCCEEDED",
            "run_id": f"run{n}" if table == "workflow_runs" else None,
            "parent_run_id": None,
        }
        row = {c: special.get(c, f"{c} {OLD_FLAG} faq {n}") for c in names}
        marks = ", ".join("?" * len(row))
        columns = ", ".join(row)
        conn.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", [*row.values()])  # noqa: S608


def _fill(path: Path) -> None:
    """Rows in every table, and enough articles that the search index has several segments."""
    conn = Database(path).connect("ledger")
    kinds = ("faq", "canned", "approved_solution")
    conn.execute("BEGIN")
    for n in range(3000):
        article = _chunk(f"k{n}", kinds[n % 3], f"Title {n}", f"word{n % 7} Grüße 你好 {n}")
        upsert_knowledge_chunk(conn, f"t{n % 2}", article)
    conn.execute("DELETE FROM knowledge_chunks WHERE id % 10 = 0")
    conn.execute("COMMIT")
    for n in range(50):
        _decide(conn, OLD_FLAG if n % 2 else "vip")
    for table in set(TABLES) - {"knowledge_chunks", "audit_trail_decisions"}:
        _fill_table(conn, table)
    conn.close()


def _everything(path: Path) -> dict[str, list[tuple[Any, ...]]]:
    conn = Database(path).connect()
    try:
        return {
            table: [tuple(r) for r in conn.execute(f"SELECT rowid, * FROM {table}")]  # noqa: S608
            for table in TABLES
        }
    finally:
        conn.close()


def test_a_filled_database_loses_nothing(old: Path) -> None:
    _fill(old)
    before = _everything(old)
    db = _open(old)
    after = _everything(old)
    assert all(before.values()), "every table has rows"
    kind = 4  # rowid, id, tenant_id, chunk_id, source_type
    before["knowledge_chunks"] = [
        (*row[:kind], NEW_KIND.get(row[kind], row[kind]), *row[kind + 1 :], "")  # version 6
        for row in before["knowledge_chunks"]
    ]
    label = "UNTRUSTED_EXTERNAL"  # the new last column (version 5)
    before["case_summaries"] = [(*row, label) for row in before["case_summaries"]]
    assert len(before["knowledge_chunks"]) > 2500 and after == before
    conn = db.connect("ledger")
    _check_index(conn)
    assert verify_hash_chain(conn, "t")
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_the_search_index_still_follows_changes(old: Path) -> None:
    conn = _open(old).connect()
    upsert_knowledge_chunk(conn, "t", _chunk("a", "article", "Kerberos login", "A new sentence"))
    conn.execute("DELETE FROM knowledge_chunks WHERE chunk_id = 'b'")
    assert [r["chunk_id"] for r in search_knowledge(conn, "t", "sentence", [])] == ["a"]
    assert search_knowledge(conn, "t", "proxy", []) == []
    _check_index(conn)


def test_the_group_of_a_ticket_is_kept(old: Path) -> None:
    conn = _open(old).connect()
    assert conn.execute("SELECT group_ref FROM ticket_shadow").fetchone()[0] == "7"


def test_the_old_knowledge_types_are_refused(old: Path) -> None:
    conn = _open(old).connect("ledger")
    with pytest.raises(sqlite3.IntegrityError):
        upsert_knowledge_chunk(conn, "t", _chunk("x", "faq", "t", "b"))


def test_the_audit_chain_keeps_its_old_words_and_goes_on(old: Path) -> None:
    conn = _open(old).connect("ledger")
    _decide(conn, "sales_follow_up_candidate")
    texts = [r[0] for r in conn.execute("SELECT decision_json FROM audit_trail_decisions")]
    assert len(texts) == 2 and OLD_FLAG in texts[0]
    assert verify_hash_chain(conn, "t")


def test_a_failed_upgrade_changes_nothing(old: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = Database(old).connect()
    rows = _rows(before)
    before.close()
    real = engine._split_sql
    monkeypatch.setattr(engine, "_split_sql", lambda sql: [*real(sql), "SELECT broken"])
    with pytest.raises(sqlite3.OperationalError):
        _open(old)
    monkeypatch.undo()
    conn = Database(old).connect()
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1 and _rows(conn) == rows
    conn.close()
    assert _open(old).connect().execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_programs_that_start_together_upgrade_once(old: Path) -> None:
    failed: list[BaseException] = []
    start = threading.Barrier(4)

    def run() -> None:
        start.wait()
        try:
            _open(old)
        except BaseException as exc:  # noqa: BLE001
            failed.append(exc)

    threads = [threading.Thread(target=run) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    conn = Database(old).connect()
    assert not failed and [row[2] for row in _rows(conn)] == [
        "article",
        "template",
        "approved_solution",
    ]


def test_a_database_of_a_newer_program_is_refused_and_not_changed(tmp_path: Path) -> None:
    path = tmp_path / "new.db"
    conn = _open(path).connect()
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(NewerDatabaseError, match="newer program"):
        _open(path)
    version = Database(path).connect().execute("PRAGMA user_version").fetchone()[0]
    assert version == SCHEMA_VERSION + 1
