"""The search tool says that it failed, and never "nothing found"."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import Harness, ticket


def test_a_failed_search_is_an_error_that_explains_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> Any:
        raise sqlite3.OperationalError("secret words of the question")

    monkeypatch.setattr("saf_core.knowledge.engine._rank", broken)
    harness = Harness(tmp_path, [ticket("t1", "Export", "It hangs.")])
    text = str(harness.call("search_knowledge", {"query": "export hangs"}))
    assert "ARTICLE_SEARCH_FAILED" in text and "Nobody knows yet" in text
    assert "Nothing found" not in text and "secret words" not in text


def test_a_filled_form_field_is_not_asked_again(tmp_path: Path) -> None:
    fields = {"custom_fields": {"f": "Windows 11"}, "customer_field_labels": {"f": "System"}}
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    plain = Harness(tmp_path / "a", [ticket("t1", "Editor", "The report editor hangs.")])
    form = Harness(tmp_path / "b", [ticket("t1", "Editor", "The report editor hangs.", **fields)])
    asked = [
        h.ok("read_ticket:times", {"ticket_id": "t1"})["missing_fields"] for h in (plain, form)
    ]
    assert "os" in asked[0] and "os" not in asked[1]
