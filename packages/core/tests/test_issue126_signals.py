"""G-07: a search without a result is said and counted; the list of steps stays small."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from core_testkit import (
    DRAFT_KB,
    KNOWLEDGE,
    REF,
    Harness,
    kb,
    rule_based,
    run_sync,
    settings,
    ticket,
)
from saf_adapter_sdk import TransientNetworkError
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core import AuthContext
from saf_core.config import KillSwitch
from saf_core.telemetry.otel import SpanRecorder

EXPORT = ticket("t1", "Export hangs", "The JSON export hangs at 99 percent.")


def _audit(h: Harness) -> dict[str, Any]:
    rows = h.rows("SELECT decision_json FROM audit_trail_decisions ORDER BY seq")
    record: dict[str, Any] = json.loads(rows[-1]["decision_json"])
    return record


def _knowledge_lines(h: Harness) -> list[str]:
    (note,) = h.notes("t1")
    return [line for line in note.splitlines() if line.startswith("Knowledge:")]


def test_1500_steps_leave_the_newest_1000() -> None:
    recorder = SpanRecorder()
    for number in range(1500):
        with recorder.span(f"step-{number}"):
            pass
    names = [span.name for span in recorder.spans]
    assert names == [f"step-{number}" for number in range(500, 1500)]


def test_an_empty_article_store_is_said_in_the_note(tmp_path: Path) -> None:
    h = Harness(tmp_path, [EXPORT], rule_based(), knowledge=[])
    h.run("t1")
    (line,) = _knowledge_lines(h)
    assert "nothing found" in line and "check the import" in line
    assert (_audit(h)["kb_found"], _audit(h)["kb_readable"]) == (0, 0)


def test_only_articles_of_this_caller_are_counted(tmp_path: Path) -> None:
    """Not those of another tenant or scope, no draft and none that is no longer valid."""
    h = Harness(tmp_path, [EXPORT], rule_based(), knowledge=[kb("kb_1", "Proxy", "Root CA.")])
    other = AuthContext(tenant_id="tenant_other")
    h.runner.knowledge.sync(
        other.tenant_id, run_sync(FakeAdapter(knowledge=KNOWLEDGE).list_knowledge())
    )
    h.run("t1")
    text = "Knowledge: nothing found. Articles that this search may read: 1."
    assert _knowledge_lines(h) == [text]
    assert _audit(h)["kb_readable"] == 1


def test_scope_state_and_validity_count_as_in_the_search(tmp_path: Path) -> None:
    h = Harness(tmp_path, [EXPORT], knowledge=[*KNOWLEDGE, DRAFT_KB])
    mine = h.runner.knowledge.count_readable(h.auth, "internal", REF)
    assert mine == len(KNOWLEDGE) - 3  # two old ones, one for another scope
    assert h.runner.knowledge.count_readable(h.auth, "public", REF) == mine - 1


def test_templates_do_not_hide_a_broken_import_of_the_articles(tmp_path: Path) -> None:
    template = kb("tpl_1", "Greeting", "Hello, thank you.", source_type="template")
    h = Harness(tmp_path, [EXPORT], rule_based(), knowledge=[template])
    h.run("t1")
    assert "check the import" in _knowledge_lines(h)[0]
    assert _audit(h)["kb_readable"] == 0


def test_a_search_with_a_result_says_nothing_new(tmp_path: Path) -> None:
    h = Harness(tmp_path, [EXPORT], rule_based())
    h.run("t1")
    assert not any("nothing found" in line for line in _knowledge_lines(h))
    assert _audit(h)["kb_found"] >= 1


def test_a_degraded_run_has_both_numbers(tmp_path: Path) -> None:
    off = settings(kill_switch=KillSwitch(default={"ai_enabled": False}))
    h = Harness(tmp_path, [EXPORT], rule_based(), core=off, knowledge=[])
    assert h.run("t1").degraded_mode == "kill_switch"
    assert (_audit(h)["kb_found"], _audit(h)["kb_readable"]) == (0, 0)


def test_a_failed_run_has_both_numbers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    h = Harness(tmp_path, [EXPORT], rule_based(), knowledge=[])

    async def down() -> list[Any]:
        raise TransientNetworkError("down")

    monkeypatch.setattr(h.adapter, "list_templates", down)
    assert h.run("t1").outcome == "FAILED"
    assert (_audit(h)["kb_found"], _audit(h)["kb_readable"]) == (0, 0)


def test_a_run_without_a_search_has_no_number(tmp_path: Path) -> None:
    """None, not 0: nobody looked."""
    h = Harness(tmp_path, [EXPORT], rule_based(), faults=["transient"])
    assert h.run("t1").outcome == "FAILED"
    assert (_audit(h)["kb_found"], _audit(h)["kb_readable"]) == (None, None)
