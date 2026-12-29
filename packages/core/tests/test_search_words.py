"""Word stems and the search words of an article."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from saf_adapter_sdk import CanonicalKnowledgeItem
from saf_core.knowledge.engine import KnowledgeEngine
from saf_core.knowledge.review_queue import CandidateNotFoundError, ReviewValidationError
from saf_core.knowledge.search_words import SearchWords
from saf_core.models import AuthContext, KnowledgeHit
from saf_core.reliability.cli import main as saf_cli
from saf_storage_sqlite import Database, init_db

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
T = "tenant_a"
AUTH = AuthContext(tenant_id=T, acl_scopes=("support",))


def article(chunk_id: str, title: str, body: str, **more: Any) -> CanonicalKnowledgeItem:
    given = {
        "source_type": "article",
        "visibility": "public",
        "status": "active",
        "language": "en",
        "source_updated_at": NOW,
    }
    return CanonicalKnowledgeItem(id=chunk_id, title=title, body=body, **{**given, **more})


ARTICLES = [
    article("signin", "Authentication failed", "Wait 30 minutes and enter the right password."),
    article("sync", "Red cross in the file sync", "SYNC-206: a changed path is too long."),
    article("kurs", "Kurse fehlen", "Einschreiben und den Schlüssel eingeben."),
    article("secret", "Special case", "Only for leads.", visibility="internal", acl_scope="leads"),
    article("old", "Former case", "Not valid.", effective_to=date(2026, 1, 1)),
]


@pytest.fixture
def db(tmp_path: Path) -> Database:
    made = init_db(tmp_path / "kb.db", fs_type_detector=lambda _p: "ext4")
    KnowledgeEngine(made).sync(T, ARTICLES)
    return made


def hits(db: Database, query: str, auth: AuthContext = AUTH) -> list[KnowledgeHit]:
    return KnowledgeEngine(db).search_verified_knowledge(query, auth, "internal", NOW)


def ids(db: Database, query: str) -> list[str]:
    return [hit.kb_id for hit in hits(db, query)]


@pytest.mark.parametrize(
    ("query", "found"),
    [
        ("it changes the paths", "sync"),
        ("SYNC-206", "sync"),
        ("Kurs Schlüssel", "kurs"),
        ("authenticate", "signin"),
    ],
)
def test_another_form_of_the_word_finds_the_article(db: Database, query: str, found: str) -> None:
    assert ids(db, query) == [found]


def test_search_words_find_an_article_and_are_not_shown(db: Database) -> None:
    assert ids(db, "I cannot log in") == []
    SearchWords(db).set(T, "signin", "cannot log in,  login ,login", "lead_support")
    (hit,) = hits(db, "My logins are refused")
    assert hit.kb_id == "signin"
    assert "log" not in f"{hit.title} {hit.body}".lower()


def test_a_sync_keeps_them_and_an_empty_text_removes_them(db: Database) -> None:
    words = SearchWords(db)
    words.set(T, "signin", "login", "lead_support")
    KnowledgeEngine(db).sync(T, [article("signin", "Authentication refused", "New text.")])
    assert ids(db, "login") == ["signin"]
    KnowledgeEngine(db).sync(T, [])
    assert ids(db, "login") == []
    KnowledgeEngine(db).sync(T, ARTICLES)
    assert ids(db, "login") == ["signin"]
    words.set(T, "signin", " , ", "lead_support")
    assert ids(db, "login") == [] and words.show(T) == []


def test_they_open_no_article_that_is_not_allowed(db: Database) -> None:
    for chunk_id in ("secret", "old"):
        SearchWords(db).set(T, chunk_id, "login", "lead_support")
    assert ids(db, "login") == []
    other = AuthContext(tenant_id="tenant_b", acl_scopes=("leads",))
    assert hits(db, "login", other) == []
    lead = AuthContext(tenant_id=T, acl_scopes=("leads",))
    assert [hit.kb_id for hit in hits(db, "login", lead)] == ["secret"]


@pytest.mark.parametrize(
    "text",
    ["mail of jane.doe" + "@" + "example.test", "x" * 61, ",".join(f"w{n}" for n in range(31))],
)
def test_personal_data_and_long_lists_are_refused(db: Database, text: str) -> None:
    with pytest.raises(ReviewValidationError):
        SearchWords(db).set(T, "signin", text, "lead_support")
    assert SearchWords(db).show(T) == []


def test_an_article_of_another_tenant_is_not_found(db: Database) -> None:
    with pytest.raises(CandidateNotFoundError):
        SearchWords(db).set("tenant_b", "signin", "login", "lead_support")
    assert SearchWords(db).show(T) == []


def run(
    db: Database, capsys: pytest.CaptureFixture[str], more: Sequence[str]
) -> tuple[int, dict[str, Any]]:
    code = saf_cli(["kb", "words", "--tenant", T, "--db", str(db.path), *more])
    out = capsys.readouterr()
    return code, json.loads(out.out or out.err)


def test_the_command_sets_and_shows_them(db: Database, capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run(db, capsys, ["--id", "signin", "--set", "login"])
    assert code == 1 and ids(db, "login") == []
    wanted = {"chunk_id": "signin", "title": "Authentication failed", "words": ["login", "sign in"]}
    given = ["--id", "signin", "--set", "login, sign in", "--reviewer", "lead_support"]
    assert run(db, capsys, given) == (0, {"ok": True, "result": wanted})
    assert run(db, capsys, []) == (0, {"ok": True, "result": [wanted]})
    conn = db.connect()
    rows = conn.execute("SELECT * FROM audit_trail_decisions").fetchall()
    conn.close()
    assert len(rows) == 1 and "sign in" not in str([tuple(row) for row in rows])


def test_words_that_the_search_skips_are_refused(db: Database) -> None:
    with pytest.raises(ReviewValidationError, match="says more"):
        SearchWords(db).set(T, "signin", "not working", "lead")


def test_an_older_database_is_named_as_the_reason(
    db: Database, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = db.connect("default")
    for name in ("ai", "ad", "au"):
        conn.execute(f"DROP TRIGGER IF EXISTS knowledge_chunks_{name}")
    conn.execute("ALTER TABLE knowledge_chunks RENAME COLUMN search_words TO later")
    conn.close()
    assert saf_cli(["kb", "words", "--tenant", T, "--db", str(db.path)]) == 2
    assert "older version" in capsys.readouterr().err
