"""The demo's article step and overview against the core's real store and commands."""

from __future__ import annotations

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from saf_core.knowledge.article_drafts import ArticleDrafts, DraftSource
from saf_core.replies.approvers import ApproverFile
from saf_core.replies.cli import Console
from saf_storage_sqlite import init_db
from saf_testkit.guided import articles, overview, store

FACT = "We delete log files 45 days after the ticket is closed."


@pytest.fixture
def state(tmp_path: Path) -> Path:
    config = {
        "adapter": {"plugin": "fake"},
        "mcp": {"tenant_id": "demo", "acl_scopes": ["team"], "database": "mcp.sqlite"},
        "article_drafts": {"enabled": True, "approver_file": "approvers.json"},
    }
    (tmp_path / "saf.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    return tmp_path


def _store(state: Path, text: str) -> str:
    db = init_db(state / "mcp.sqlite", fs_type_detector=lambda _: "ext4")
    drafts = ArticleDrafts(db, clock=lambda: datetime.now(UTC))
    article = drafts.checked("How long we keep log files", text, "team")
    draft, _ = drafts.store(DraftSource("demo", "7", "customer_1"), article)
    return draft.chunk_id


def test_without_a_store_no_draft_waits(state: Path) -> None:
    assert articles.waiting(state, "45 days") is None
    assert not (state / "mcp.sqlite").exists()


def test_only_the_draft_with_the_fact_is_found(state: Path) -> None:
    _store(state, "We keep nothing.")
    assert articles.waiting(state, "45 days") is None
    assert articles.waiting(state, "45 days") != _store(state, FACT)
    assert articles.waiting(state, "45 days") is not None


def test_the_draft_is_approved_with_the_command_of_the_core(
    state: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    phrase = "FAKE correct horse battery"
    ApproverFile(state / "approvers.json").register(store.APPROVER, phrase)
    person = Console(lambda: True, lambda _: phrase, lambda _: None, lambda _: "", lambda: 100)
    monkeypatch.setattr("saf_core.replies.cli.Console", lambda **_: person)
    draft = _store(state, FACT)
    desk = SimpleNamespace(state=state, approving=contextlib.nullcontext)
    assert articles.approve_as_person(desk, draft) == ""  # type: ignore[arg-type]
    assert articles.waiting(state, "45 days") is None


def test_the_overview_says_who_is_needed() -> None:
    case = {"ticket_id": "7", "reason": "send_unknown", "settle_with": "saf-cli reply check"}
    said = overview.lines({"needs_a_person": [case]})
    assert said == ["Ticket 7: send unknown. Settle it with: saf-cli reply check"]
    assert overview.lines({"needs_a_person": []}) == [overview.NOBODY]
    assert "did not work" in overview.lines({"error": "no database"})[0]


def test_the_overview_shows_counts_and_rights_in_words() -> None:
    times = {"median": 31, "of": 6}
    counts = {"replies": {"approved": 6, "seconds_to_decide": times}, "pictures": "too few"}
    said = overview.lines({"needs_a_person": [], "approvals": counts})
    assert said[-2:] == [
        "  replies: approved 6, seconds to decide median 31, of 6",
        "  pictures: too few",
    ]

    def listed(_: list[str], console: Console) -> int:
        one = {"approver": "demo", "confirmed": True, "may": ["approve_replies"]}
        console.write(json.dumps([one]))
        return 0

    assert overview.approvers(Path(), listed) == ["demo: approve replies"]
    assert overview.approvers(Path(), lambda *_: 2) == []
