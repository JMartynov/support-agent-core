"""A search that fails is not "no article found"."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from core_testkit import Harness, rule_based, ticket
from saf_core.gateway.errors import ArticleSearchFailedError
from saf_core.reliability.health import check_health

EXPORT = ticket("t1", "Export hangs", "The JSON export hangs at 99 percent.")


def _break(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: object) -> Any:
        raise sqlite3.OperationalError("no such table: with the words of the question")

    monkeypatch.setattr("saf_core.knowledge.engine._rank", broken)


def _run(h: Harness) -> tuple[str, dict[str, Any]]:
    h.run("t1")
    (note,) = h.notes("t1")
    rows = h.rows("SELECT decision_json FROM audit_trail_decisions ORDER BY seq")
    return note, json.loads(rows[-1]["decision_json"])


def test_note_and_record_name_the_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(tmp_path, [EXPORT], rule_based())
    _break(h, monkeypatch)
    note, record = _run(h)
    assert "the search in the articles failed" in note and "nothing found" not in note.lower()
    assert record["kb_search_failed"] is True and record["kb_found"] is None
    assert record["error_code"] == ArticleSearchFailedError.code


def test_the_model_is_told(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = rule_based()
    h = Harness(tmp_path, [EXPORT], llm)
    _break(h, monkeypatch)
    seen: list[str] = []
    complete = llm.complete

    async def watched(request: Any) -> Any:
        seen.append(str(request))
        return await complete(request)

    monkeypatch.setattr(llm, "complete", watched)
    _run(h)
    assert seen and all("the search in the articles failed" in text for text in seen)


def test_health_counts_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(tmp_path, [EXPORT], rule_based())
    _break(h, monkeypatch)
    _run(h)
    conn = h.db.connect()
    health = check_health(conn, h.auth.tenant_id, datetime.now(UTC))
    conn.close()
    assert health is not None and "failed_searches" in health.problems
    assert health.numbers["failed_searches"] == {"count": 1, "of_runs": 1, "percent": None}
