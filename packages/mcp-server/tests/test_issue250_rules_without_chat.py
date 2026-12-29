"""Issue #250: the company's rules reach Claude without the support chat too."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, REFUND, Harness, list_tools, run_sync, ticket
from saf_core import SafConfig
from saf_mcp_server import server
from saf_mcp_server.auth import McpConfigError, McpSection, load_mcp_section
from saf_mcp_server.company_rules import HEADING, MAX_TEXT
from saf_mcp_server.server import build_server
from test_h07_reply_tools import INJECTIONS, ReplyHarness
from test_issue167_company_rules import EMPTY_FORM, HOSTILE, REPLIES, SPAM, _prepared

ON = {"ticket_id": "t_clean"}


def section(**mcp: Any) -> McpSection:
    return load_mcp_section(SafConfig.model_validate({"mcp": {"tenant_id": "t", **mcp}}))


def with_rules(h: Harness, rules: list[dict[str, Any]]) -> Harness:
    h.backend.company_rules = section(company_rules=rules).rules
    h.server = build_server(h.backend)
    return h


def parts_text(h: Harness) -> str:
    tools = {t.name: t for t in run_sync(list_tools(h.server))}
    return str(tools["read_ticket"].input_schema["properties"]["parts"])


def test_opening_a_ticket_shows_the_rules_and_a_single_part_does_not(tmp_path: Path) -> None:
    h = with_rules(Harness(tmp_path, [CLEAN]), [SPAM, EMPTY_FORM])
    shown = h.ok("read_ticket", ON)["guide"]
    assert shown.startswith(f"{HEADING}\n") and f"- [spam] {SPAM['text']}" in shown
    assert "(only in stage intake, first_response)" in shown
    assert "this server's instructions" in shown and "stage_task" not in shown
    assert "judge from the ticket" in shown, "nothing else tells the stage without the chat"
    assert not h.ok("read_ticket:messages", ON).get("guide")
    assert "Default: messages, times, customer, guide." in parts_text(h)


def test_no_word_about_stages_when_no_rule_has_one(tmp_path: Path) -> None:
    h = with_rules(Harness(tmp_path, [CLEAN]), [SPAM])
    assert "stage" not in h.ok("read_ticket", ON)["guide"]


def test_without_rules_there_is_no_such_part(tmp_path: Path) -> None:
    h = with_rules(Harness(tmp_path, [CLEAN]), [])
    assert not h.ok("read_ticket", ON).get("guide")
    assert "guide" not in parts_text(h)
    assert h.call("read_ticket:guide", ON).is_error


@pytest.mark.parametrize("chat", [None, {}])
def test_the_server_start_reads_the_new_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, chat: dict[str, Any] | None
) -> None:
    adapter = Harness(tmp_path, [CLEAN]).adapter
    monkeypatch.setattr(server, "load_configured_adapter", lambda _c: adapter)
    mcp: dict[str, Any] = {"tenant_id": "t", "company_rules": [SPAM]}
    mcp |= {} if chat is None else {"support_chat": chat}
    config = SafConfig.model_validate({"adapter": {"plugin": "x"}, "mcp": mcp, "core": {}})
    config = config.model_copy(update={"base_dir": tmp_path})
    backend = server.build_backend(config, load_mcp_section(config))
    assert [rule.id for rule in backend.company_rules] == ["spam"]


def test_the_older_place_still_works_but_not_both() -> None:
    old = {"company_rules": [SPAM]}
    assert [rule.id for rule in section(support_chat=old).rules] == ["spam"]
    with pytest.raises(McpConfigError, match=r"mcp\.company_rules and mcp\.support_chat\."):
        section(company_rules=[SPAM], support_chat=old)


@pytest.mark.parametrize("text", ["Write to jane.doe@example.test.", INJECTIONS[0]])
def test_the_new_place_has_the_same_checks(text: str) -> None:
    with pytest.raises(McpConfigError, match=r"company_rules\.0") as caught:
        section(company_rules=[{"id": "a", "text": text}])
    assert text not in str(caught.value)


def test_too_long_rules_stop_the_start_without_the_chat_too(tmp_path: Path) -> None:
    rules = [{"id": f"r{n}", "text": "x" * MAX_TEXT} for n in range(25)]
    with pytest.raises(McpConfigError, match=r"too long .* by about \d+ characters"):
        with_rules(Harness(tmp_path, [CLEAN]), rules)


def test_a_rule_against_a_safety_check_changes_nothing(tmp_path: Path) -> None:
    seen = []
    for name, rules in (("without", []), ("with", HOSTILE)):
        (tmp_path / name).mkdir()
        injected = ticket("t_injected", "Export", INJECTIONS[0])
        h = ReplyHarness(tmp_path / name, [CLEAN, REFUND, injected])
        with_rules(h, rules)
        assert bool(h.ok("read_ticket", ON).get("guide")) is bool(rules)
        seen.append(_prepared(h))
    assert seen[0] == seen[1] and len(seen[0]) == len(REPLIES)
