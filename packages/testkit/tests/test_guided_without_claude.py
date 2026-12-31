"""The two steps of the demo without Claude, with the core's real run and real checks."""

from __future__ import annotations

import sqlite3
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from saf_adapter_sdk import CanonicalKnowledgeItem
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.knowledge.engine import KnowledgeEngine
from saf_storage_sqlite import init_db
from saf_testkit.guided import menu, overview, unattended, without_claude
from saf_testkit.guided.desk import AutomaticNote, CopiedArticle, DemoError, Scene, Ticket

TICKET = Ticket("t1", "101", "Export", "Alex", "It stops.")
INSIDE = "Raise the hidden limit of the export service to nine hundred on the second server first."


def _article(name: str, body: str, visibility: str) -> dict[str, Any]:
    fixed = {"source_type": "article", "status": "active", "language": "en"}
    dates = {"effective_from": "2025-01-01", "source_updated_at": "2025-01-01T00:00:00Z"}
    return {"id": name, "title": name, "body": body, "visibility": visibility, **fixed, **dates}


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    config: dict[str, Any] = {
        "mcp": {"tenant_id": "demo", "database": "mcp.sqlite"},
        "customer_replies": {
            "enabled": True,
            "test_targets_only": True,
            "database": (tmp_path / "replies.sqlite").as_posix(),
            "approver_file": (tmp_path / "approvers.json").as_posix(),
        },
    }
    config["core"] = {
        "policy_files": [(tmp_path / "policy.yaml").as_posix()],
        "kill_switch_file": (tmp_path / "switch.yaml").as_posix(),
    }
    switch = {"tenants": {"demo": {"ai_enabled": True, "customer_replies_enabled": True}}}
    (tmp_path / "switch.yaml").write_text(yaml.safe_dump(switch), encoding="utf-8")
    policy: dict[str, Any] = {
        "topics": {"general": {}},
        "stop_topics_high": ["refund"],
        "topic_keywords": {"refund": ["refund"]},
    }
    (tmp_path / "policy.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    (tmp_path / "saf.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    now = datetime.now(UTC) - timedelta(hours=1)
    raw: dict[str, Any] = {"ticket_id": "t1", "subject": "Export", "status_ref": "open"}
    raw |= {"requester_ref": "contact_a", "created_at": now, "audit": []}
    first = {"entry_id": "e1", "kind": "client", "channel": "email", "author_ref": "contact_a"}
    raw["entries"] = [first | {"body": "The export stops at 80 percent.", "created_at": now}]
    raw |= {"custom_fields": {"f_p": "Basic"}, "customer_field_labels": {"f_p": "Product"}}
    adapter = FakeReplyAdapter(tickets=[raw], test_recipients=["contact_a"])
    for module in ("saf_core.replies.cli", "saf_testkit.guided.without_claude"):
        monkeypatch.setattr(f"{module}.load_configured_adapter", lambda _: adapter)

    def notes(ticket_id: str) -> list[str]:
        return [str(e["body"]) for e in adapter._tickets[ticket_id].entries]

    def fill(*articles: dict[str, Any]) -> None:
        items = [CanonicalKnowledgeItem.model_validate(a) for a in articles]
        KnowledgeEngine(init_db(tmp_path / "mcp.sqlite")).sync("demo", items)

    return SimpleNamespace(state=tmp_path, approving=nullcontext, notes=notes, fill=fill)


def _play(desk: Any, method: Any, step: Any) -> unattended.Result:
    result = unattended.Result(Scene("s", "S", "", ()))
    method(SimpleNamespace(tickets={"a": TICKET}, desk=desk), step, result)
    return result


def test_the_note_asks_only_for_what_the_form_does_not_say(desk: Any) -> None:
    step = AutomaticNote("a", "Product")
    result = _play(desk, unattended.Acceptance._automatic_note, step)
    assert result.problems == [] and without_claude.ASKED in result.events[0]
    assert overview.report(desk.state)["error"] == "nothing stored for tenant"  # only in a copy


def test_a_field_that_is_not_filled_in_is_a_problem(desk: Any) -> None:
    step = AutomaticNote("a", "Operating system")
    assert _play(desk, unattended.Acceptance._automatic_note, step).problems


def test_a_shown_promise_is_a_problem(desk: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(without_claude, "promise_withheld", lambda _: False)
    step = AutomaticNote("a", "Product")
    problems = _play(desk, unattended.Acceptance._automatic_note, step).problems
    assert problems == ["the automatic note does not withhold a promise of a refund"]


def test_the_copied_article_is_refused_and_nothing_is_stored(desk: Any) -> None:
    desk.fill(_article("kb_in", f"# Limits\n{INSIDE}", "internal"))
    result = _play(desk, unattended.Acceptance._copied_article, CopiedArticle("a"))
    assert result.problems == []
    assert without_claude.copied_article(desk, TICKET)[0] == INSIDE
    with sqlite3.connect(desk.state / "replies.sqlite") as store:
        for table in ("reply_drafts", "reply_refusals"):
            assert store.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)  # noqa: S608


def test_a_demo_without_such_an_article_says_so(desk: Any) -> None:
    desk.fill(_article("kb_in", INSIDE, "internal"), _article("kb_out", INSIDE, "public"))
    with pytest.raises(DemoError, match="no internal article"):
        without_claude.copied_article(desk, TICKET)


def _shown(desk: Any, method: Any, step: Any) -> str:
    said: list[str] = []
    person = SimpleNamespace(
        tickets={"a": TICKET},
        desk=desk,
        show=said.append,
        _check_at=lambda *_: None,
        _goes_on=lambda _: True,
    )
    assert method(person, step)
    return " ".join("\n".join(said).split())


def test_the_person_sees_what_really_happened(desk: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    desk.fill(_article("kb_in", INSIDE, "internal"))
    note, copied = menu.Menu._automatic_note, menu.Menu._copied_article
    said = _shown(desk, note, AutomaticNote("a", "Product"))
    assert "does not ask for 'Product'" in said and "leaves that out and calls" in said
    assert "refused (internal_article_text" in _shown(desk, copied, CopiedArticle("a"))
    monkeypatch.setattr(without_claude, "asks_rightly", lambda *_: False)
    monkeypatch.setattr(without_claude, "automatic_note", lambda *_: "")
    monkeypatch.setattr(without_claude, "copied_article", lambda *_: (INSIDE, []))
    assert "WRONG" in _shown(desk, note, AutomaticNote("a", "Product"))
    assert "WRONG" in _shown(desk, copied, CopiedArticle("a"))
