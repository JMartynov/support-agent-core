"""Migration 005 (H-02): the trust label of a case summary moves from the text to its own column."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from saf_storage_sqlite import Database, engine, init_db

EXTERNAL = "UNTRUSTED_EXTERNAL"
#: What the column ``summary`` held before, and the text and label that it must become.
ROWS: dict[str, tuple[str, str, str]] = {
    "archive": (
        json.dumps({"v": 1, "taint": "UNTRUSTED_ARCHIVE", "text": "Grüße, 'quoted'\nline two"}),
        "Grüße, 'quoted'\nline two",
        "UNTRUSTED_ARCHIVE",
    ),
    "external": (
        json.dumps({"v": 1, "taint": EXTERNAL, "text": "The export fails."}),
        "The export fails.",
        EXTERNAL,
    ),
    "empty": (json.dumps({"v": 1, "taint": "TRUSTED_SYSTEM", "text": ""}), "", "TRUSTED_SYSTEM"),
    "plain": ("no envelope", "no envelope", EXTERNAL),
    "cut": ('{"v": 1, "taint": "TRUSTED_SY', '{"v": 1, "taint": "TRUSTED_SY', EXTERNAL),
    "number": ("17", "17", EXTERNAL),
    "list": ('["text", "taint"]', '["text", "taint"]', EXTERNAL),
    "no_label": ('{"text": "a"}', '{"text": "a"}', EXTERNAL),
    "wrong_label": (
        '{"taint": "HARMLESS", "text": "a"}',
        '{"taint": "HARMLESS", "text": "a"}',
        EXTERNAL,
    ),
    "no_text": (
        '{"taint": "TRUSTED_SYSTEM", "text": {"a": 1}}',
        '{"taint": "TRUSTED_SYSTEM", "text": {"a": 1}}',
        EXTERNAL,
    ),
}
OTHER = "summary_id, subject_ref, ticket_id, blob_ref, created_at, expires_at"


def _rows(path: Path, columns: str) -> list[tuple[Any, ...]]:
    conn = Database(path).connect()
    try:
        query = f"SELECT {columns} FROM case_summaries ORDER BY summary_id"  # noqa: S608
        return [tuple(row) for row in conn.execute(query)]
    finally:
        conn.close()


def _version(path: Path) -> int:
    conn = Database(path).connect()
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _of_version(path: Path, version: int, monkeypatch: pytest.MonkeyPatch) -> Path:
    with monkeypatch.context() as old:
        old.setattr(engine, "MIGRATIONS", engine.MIGRATIONS[:version])
        db = init_db(path)
    conn = db.connect()
    for name, (stored, _, _) in ROWS.items():
        conn.execute(
            "INSERT INTO case_summaries VALUES ('t', ?, 'subj', '7', ?, 'blob', 'then', 'later')",
            (name, stored),
        )
    conn.close()
    return path


def _check(path: Path, before: list[tuple[Any, ...]]) -> None:
    expected = [(name, *ROWS[name][1:]) for name in sorted(ROWS)]
    assert _rows(path, "summary_id, summary, taint") == expected
    assert _rows(path, OTHER) == before
    assert _version(path) == engine.SCHEMA_VERSION


@pytest.mark.parametrize("version", [1, 2, 3, 4])
def test_every_earlier_version_keeps_its_summaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: int
) -> None:
    path = _of_version(tmp_path / "saf.db", version, monkeypatch)
    before = _rows(path, OTHER)
    assert _version(path) == version and len(before) == len(ROWS)
    for _ in range(2):  # the second start changes nothing
        init_db(path)
        _check(path, before)


def test_a_text_that_looks_like_an_envelope_stays_after_the_upgrade(tmp_path: Path) -> None:
    path = tmp_path / "saf.db"
    conn = init_db(path).connect()
    text = ROWS["external"][0]
    conn.execute(
        "INSERT INTO case_summaries (tenant_id, summary_id, subject_ref, summary, created_at) "
        "VALUES ('t', 's', 'subj', ?, 'then')",
        (text,),
    )
    conn.close()
    init_db(path)
    assert _rows(path, "summary, taint") == [(text, EXTERNAL)]


def test_a_program_that_dies_in_the_upgrade_loses_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The files as they are on the disk in the middle of the transaction."""
    path = _of_version(tmp_path / "saf.db", 4, monkeypatch)
    before, stored = _rows(path, OTHER), _rows(path, "summary")
    died = tmp_path / "died"
    died.mkdir()
    real = engine._split_sql

    def die(sql: str) -> list[str]:
        class Last(list[str]):
            def __iter__(self) -> Any:
                yield from super().__iter__()
                for file in tmp_path.glob("saf.db*"):
                    if not file.name.endswith("-shm"):
                        shutil.copy(file, died)
                raise KeyboardInterrupt

        return Last(real(sql))

    with monkeypatch.context() as dying:
        dying.setattr(engine, "_split_sql", die)
        with pytest.raises(KeyboardInterrupt):
            init_db(path)
    for left in (path, died / "saf.db"):
        assert _version(left) == 4 and _rows(left, "summary") == stored
        init_db(left)
        _check(left, before)


def test_an_unknown_label_is_refused(tmp_path: Path) -> None:
    conn = init_db(tmp_path / "saf.db").connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO case_summaries (tenant_id, summary_id, subject_ref, summary, created_at, "
            "taint) VALUES ('t', 's', 'subj', 'x', 'then', 'HARMLESS')"
        )
    conn.close()
