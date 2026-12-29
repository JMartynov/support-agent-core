"""An older database gets the new search index with everything it held."""

from __future__ import annotations

from pathlib import Path

import pytest
from saf_storage_sqlite import engine, init_db, search_knowledge, upsert_knowledge_chunk

CHUNK = {
    "chunk_id": "a",
    "source_type": "article",
    "title": "Changed path",
    "body": "Rename the folders.",
    "visibility": "public",
    "status": "active",
    "language": "en",
    "source_updated_at": "2026-01-01T00:00:00+00:00",
}


def test_the_index_is_built_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "saf.db"
    with monkeypatch.context() as patch:
        patch.setattr(engine, "MIGRATIONS", engine.MIGRATIONS[:5])
        conn = init_db(path, fs_type_detector=lambda _p: "ext4").connect("ledger")
        upsert_knowledge_chunk(conn, "t", CHUNK)
        assert search_knowledge(conn, "t", "changes", []) == []
        conn.close()
    conn = init_db(path, fs_type_detector=lambda _p: "ext4").connect("ledger")
    assert [hit["chunk_id"] for hit in search_knowledge(conn, "t", "changes", [])] == ["a"]
    conn.execute("UPDATE knowledge_chunks SET search_words = 'directory'")
    upsert_knowledge_chunk(conn, "t", {**CHUNK, "title": "Another title"})
    assert search_knowledge(conn, "t", "changes", []) == []
    assert len(search_knowledge(conn, "t", "directories", [])) == 1
    conn.execute("DELETE FROM knowledge_chunks")
    conn.execute("INSERT INTO knowledge_fts (knowledge_fts, rank) VALUES ('integrity-check', 1)")
    assert search_knowledge(conn, "t", "directories", []) == []
    conn.close()
