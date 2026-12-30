"""The demo's article step and overview against the core's real store and commands."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from saf_core.knowledge.article_drafts import ArticleDrafts, DraftSource
from saf_core.reliability import AuditTrailWriter
from saf_core.replies.approvers import ApproverFile
from saf_core.replies.cli import Console
from saf_storage_sqlite import Database, init_db
from saf_testkit.guided import articles, common, overview, store, unattended
from saf_testkit.guided.desk import Publish, Say, Scene
from saf_testkit.guided.session import Turn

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


def test_the_article_is_found_in_the_words_of_claude_and_after_the_approval(
    state: Path,
) -> None:
    scene = common.draft_as_note("a", "It is gone.", "article")
    [step] = [step for step in scene.steps if isinstance(step, Publish)]
    for text in ("We keep them 45 days.", "A 45-day limit.", "Kept for 45 calendar days."):
        draft = _store(state, text)
        assert articles.waiting(state, step.holds) == draft
    assert not articles.approved(state, step.holds)
    with closing(sqlite3.connect(state / "mcp.sqlite")) as db, db:
        db.execute("UPDATE knowledge_chunks SET status = 'active'")
    assert articles.approved(state, step.holds) and articles.waiting(state, step.holds) is None


def test_an_article_that_is_stored_too_early_fails_the_scene(state: Path) -> None:
    ask = Say("Make an article of this.", no_article="45 days")
    for problems in (0, 1):
        result = unattended.Result(Scene("s", "S", "", (ask,)))

        def say(_: str, into: unattended.Result) -> None:
            into.turns.append(Turn("q", "a", []))

        test = SimpleNamespace(tickets={}, _say=say, desk=SimpleNamespace(state=state))
        unattended.Acceptance._ask_for(test, ask, result)  # type: ignore[arg-type]
        assert len(result.problems) == problems
        _store(state, FACT)


def test_the_overview_says_who_is_needed() -> None:
    case = {"ticket_id": "7", "reason": "unclear_reply", "settle_with": "saf-cli reply check"}
    said = overview.lines({"needs_a_person": [case], "problems": ["unclear_replies"], "exit": 2})
    assert said == [
        "Ticket 7: unclear reply. Settle it with:",
        "    saf-cli reply check",
        "Look at this: unclear replies.",
    ]
    assert overview.lines({"needs_a_person": [], "problems": [], "exit": 0}) == [overview.NOBODY]
    assert "did not work" in overview.lines({"error": "no database", "exit": 2})[0]


def test_no_all_clear_when_a_part_of_the_check_failed(state: Path) -> None:
    _store(state, FACT)
    record = {"action": "made_up", "reasons": [], "approved_by": "nobody"}
    AuditTrailWriter(Database(state / "mcp.sqlite")).append("demo", "made_up", record)
    assert overview.all_clear(overview.report(state))
    config = yaml.safe_load((state / "saf.yaml").read_text(encoding="utf-8"))
    config["customer_replies"] = {"enabled": True, "database": "replies.sqlite"}
    (state / "saf.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    (state / "replies.sqlite").write_text("FAKE no database at all", encoding="utf-8")
    found = overview.report(state)
    assert not overview.all_clear(found) and overview.NOBODY not in overview.lines(found)


def test_the_overview_shows_counts_and_rights_in_words() -> None:
    times = {"median": 31, "of": 6}
    counts = {"replies": {"approved": 6, "seconds_to_decide": times}, "pictures": "too few"}
    clear = {"needs_a_person": [], "problems": [], "exit": 0}
    assert overview.lines({**clear, "approvals": counts})[-2:] == [
        "  replies: approved 6, seconds to decide median 31, of 6",
        "  pictures: too few",
    ]

    def listed(may: list[str]) -> list[str]:
        def main(_: list[str], console: Console) -> int:
            console.write(json.dumps([{"approver": "demo", "confirmed": True, "may": may}]))
            return 0

        return overview.approvers(Path(), main)

    assert listed(["approve_replies"]) == ["demo: approve replies"]
    assert listed(["change:every", "change:group_ref"]) == ["demo: change every ticket field"]
    assert "could not be read" in overview.approvers(Path(), lambda *_: 2)[0]
