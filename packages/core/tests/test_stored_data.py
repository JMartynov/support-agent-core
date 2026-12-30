"""Deleting a person leaves nothing of them, and every table has a line in docs/stored-data.md."""

from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
from core_testkit import AUTH, REF, Harness, make_db, rule_based, ticket
from saf_core.memory import cli
from saf_core.memory.manager import MemoryManager
from saf_core.memory.retention import MARKS_KEPT
from saf_storage_sqlite import Database

ROOT = Path(__file__).resolve().parents[3]
CREATED = re.compile(r"CREATE (?:VIRTUAL )?TABLE (?:IF NOT EXISTS )?(?!temp\.)(\w+|\{\w+\})")
NAMED = re.compile(r"^(?:TABLE|EXPORTS) = \"(\w+)\"", re.M)
#: A name while a migration runs.
PASSING = {"knowledge_chunks_new"}


def _tables() -> set[str]:
    found: set[str] = set()
    for package in ("core", "mcp-server", "storage-sqlite"):
        for path in (ROOT / "packages" / package / "src").rglob("*"):
            if path.suffix not in (".py", ".sql"):
                continue
            text = path.read_text(encoding="utf-8")
            for name in CREATED.findall(text):
                found |= set(NAMED.findall(text)) if name.startswith("{") else {name}
    return found - PASSING


def test_every_table_has_a_line_in_the_document() -> None:
    text = (ROOT / "docs" / "stored-data.md").read_text(encoding="utf-8")
    lines = [line.split("|")[1] for line in text.splitlines() if line.startswith("| `")]
    documented = set(re.findall(r"`(\w+)`", " ".join(lines)))
    tables = _tables()
    assert len(tables) > 20
    assert tables - documented == set(), "write down what it holds and when it is deleted"
    gone = {name for name in documented - tables if name != "saf_attachments"}
    assert gone == set(), "no program creates it any more"


def _everything(db: Database) -> str:
    conn = db.connect()
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
        own = [n for n in names if n not in ("audit_trail_decisions", "sqlite_sequence")]
        return "\n".join(str(tuple(r)) for n in own for r in conn.execute(f"SELECT * FROM {n}"))  # noqa: S608
    finally:
        conn.close()


@pytest.fixture
def run_of_two(tmp_path: Path) -> Harness:
    tickets = [
        ticket("t_one", "Export hangs", "The export hangs since today.", contact="subj_gone"),
        ticket("t_two", "Export hangs", "The export hangs since today.", contact="subj_stays"),
    ]
    h = Harness(tmp_path, tickets, llm=rule_based())
    for name in ("t_one", "t_two"):
        h.run(name)
    return h


def test_a_deleted_person_leaves_no_mark(run_of_two: Harness) -> None:
    db = run_of_two.db
    marks = "SELECT ticket_id FROM ticket_shadow ORDER BY ticket_id"
    assert [r["ticket_id"] for r in run_of_two.rows(marks)] == ["t_one", "t_two"]
    memory = MemoryManager(db)
    counted = memory.delete_subject(AUTH.tenant_id, "subj_gone")
    assert counted.counts["ticket_shadow"] == 1 and len(run_of_two.rows(marks)) == 2
    done = memory.delete_subject(AUTH.tenant_id, "subj_gone", confirm=True)
    assert done.ok and done.counts["ticket_shadow"] == 1
    assert [r["ticket_id"] for r in run_of_two.rows(marks)] == ["t_two"]
    assert "subj_gone" not in _everything(db)


def test_another_tenant_keeps_its_marks(run_of_two: Harness) -> None:
    MemoryManager(run_of_two.db).delete_subject("another", "subj_gone", confirm=True)
    assert len(run_of_two.rows("SELECT * FROM ticket_shadow")) == 2


def test_old_marks_end(run_of_two: Harness) -> None:
    memory = MemoryManager(run_of_two.db)
    assert memory.purge_expired(AUTH.tenant_id, REF).marks == 0
    later = REF + MARKS_KEPT - timedelta(hours=1)
    assert memory.purge_expired(AUTH.tenant_id, later + timedelta(hours=2)).marks == 2
    assert run_of_two.rows("SELECT * FROM ticket_shadow") == []


def test_an_empty_database_has_nothing_to_delete(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    assert MemoryManager(db).purge_expired(AUTH.tenant_id, REF).marks == 0


def test_the_time_for_old_marks_can_be_set(
    run_of_two: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    purge = ["memory", "purge-expired", "--tenant", run_of_two.auth.tenant_id]
    purge += ["--db", str(run_of_two.db.path), "--now", "2100-01-01T00:00:00+00:00"]
    assert cli.main([*purge, "--marks-days", "90000"]) == 0
    assert json.loads(capsys.readouterr().out)["ticket_shadow"] == 0
    assert cli.main([*purge, "--marks-days", "0"]) == 2
    capsys.readouterr()
    assert cli.main(purge) == 0
    assert json.loads(capsys.readouterr().out)["ticket_shadow"] > 0


def test_an_empty_person_is_refused(run_of_two: Harness) -> None:
    erase = ["gdpr", "delete-subject", "--tenant", run_of_two.auth.tenant_id]
    erase += ["--db", str(run_of_two.db.path), "--subject"]
    assert cli.main([*erase, " "]) == 2


def test_copies_of_pictures_go_too(
    run_of_two: Harness, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    left = run_of_two.db.path.with_name("saf_pictures_view") / "picture_0123.png"
    left.parent.mkdir()
    left.write_bytes(b"TEST")
    erase = ["gdpr", "delete-subject", "--tenant", run_of_two.auth.tenant_id]
    erase += ["--db", str(run_of_two.db.path), "--subject", "subj_gone"]
    assert cli.main(erase) == 0 and left.exists()  # a dry run
    (tmp_path / "other").mkdir()
    erase += ["--confirm", "--erasure-copy", str(tmp_path / "other" / "list.jsonl")]
    assert cli.main(erase) == 0, capsys.readouterr().out
    assert not left.exists()
