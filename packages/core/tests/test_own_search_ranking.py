"""The order of the results depends only on articles that the caller may read."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from saf_adapter_sdk import CanonicalKnowledgeItem
from saf_core.gateway.errors import ArticleSearchFailedError
from saf_core.gateway.gateway import _search_errors
from saf_core.knowledge import engine
from saf_core.knowledge.engine import KnowledgeEngine
from saf_core.models import AuthContext
from saf_storage_sqlite import Database, init_db

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
OWN, OTHER = "tenant_a", "tenant_b"
AUTH = AuthContext(tenant_id=OWN, acl_scopes=("support",))
QUERY = "printer offline"


def article(chunk_id: str, body: str, **more: Any) -> CanonicalKnowledgeItem:
    given: dict[str, Any] = {"source_type": "article", "visibility": "public", "status": "active"}
    given |= {"language": "en", "source_updated_at": NOW, "title": "Note"}
    return CanonicalKnowledgeItem(id=chunk_id, body=body, **{**given, **more})


#: "printer" is rare here, so its article comes first.
ARTICLES = [
    article("rare", "The printer waits."),
    article("usual-1", "The laptop is offline."),
    article("usual-2", "The scanner is offline."),
    *(article(f"rest-{n}", "Something else entirely.") for n in range(6)),
]


def crowd(**more: Any) -> list[CanonicalKnowledgeItem]:
    """In all articles together "printer" is the usual word."""
    return [article(f"crowd-{n}", "The printer prints.", **more) for n in range(60)]


def _another_organisation(kb: KnowledgeEngine) -> None:
    kb.sync(OTHER, crowd())


def _another_team(kb: KnowledgeEngine) -> None:
    kb.sync(OWN, [*ARTICLES, *crowd(visibility="internal", acl_scope="leads")])


def _expired(kb: KnowledgeEngine) -> None:
    kb.sync(OWN, [*ARTICLES, *crowd(effective_to=date(2026, 1, 1))])


def _withdrawn(kb: KnowledgeEngine) -> None:
    kb.sync(OWN, [*ARTICLES, *crowd()])
    kb.sync(OWN, ARTICLES)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    made = init_db(tmp_path / "kb.db", fs_type_detector=lambda _p: "ext4")
    KnowledgeEngine(made).sync(OWN, ARTICLES)
    return made


def found(db: Database) -> list[str]:
    hits = KnowledgeEngine(db).search_verified_knowledge(QUERY, AUTH, "internal", NOW)
    return [hit.kb_id for hit in hits]


@pytest.mark.parametrize("add", [_another_organisation, _another_team, _expired, _withdrawn])
def test_articles_that_are_not_shown_do_not_change_the_order(
    db: Database, add: Callable[[KnowledgeEngine], None]
) -> None:
    alone = found(db)
    assert alone[0] == "rare"
    add(KnowledgeEngine(db))
    assert found(db) == alone


def _fails(db: Database) -> None:
    """As every caller searches: through the gateway, which logs and reports the failure."""
    with pytest.raises(ArticleSearchFailedError), _search_errors():
        found(db)


def test_a_search_that_fails_is_logged_without_the_question(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(engine, "_OWN_INDEX_SQL", f"CREATE BROKEN '{QUERY}'")
    _fails(db)
    assert "knowledge search failed: SQLITE_ERROR" in caplog.text and QUERY not in caplog.text


def test_a_failure_without_an_error_name_is_no_crash(
    db: Database, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_: object) -> None:
        raise sqlite3.OperationalError(f"Could not decode {QUERY}")

    monkeypatch.setattr(engine, "_rank", broken)
    _fails(db)
    assert "knowledge search failed: unknown" in caplog.text and QUERY not in caplog.text
