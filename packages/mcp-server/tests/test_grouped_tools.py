"""Few tools with parts and kinds: what they cost, one read of the helpdesk, and clear refusals."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import list_tools, run_sync, text_of
from saf_adapter_sdk import CanonicalTicketBundle
from saf_core.changes import ChangesConfig
from saf_core.knowledge.article_drafts import ArticleDraftsConfig
from saf_core.replies.unfit_wording import TOOL_NAME
from saf_mcp_server import attachments, tools_article, tools_changes, tools_note, tools_ticket
from saf_mcp_server.auth import AttachmentsSection
from saf_mcp_server.server import ALWAYS_LOADED, _offered, build_server
from saf_testkit import steps
from test_h16_ticket_search import SearchHarness

ALL = {
    "read_ticket",
    "find_tickets",
    "search_knowledge",
    "open_ticket_file",
    "write_note",
    "prepare_customer_reply",
}
CONTENT: dict[str, dict[str, Any]] = {
    "note": {"text": "x"},
    "draft": {"draft": {"text": "x"}},
    "handover": {"reason": "AMBIGUOUS"},
    "second_level": {"tags": ["x"]},
    "article": {"title": "x", "text": "x"},
}


@pytest.fixture
def h(tmp_path: Path) -> SearchHarness:
    """A server with everything switched on."""
    harness = SearchHarness(tmp_path)
    harness.backend.chat_stages = {}
    section = AttachmentsSection(enabled=True, folder=tmp_path / "files")
    attachments.enable(harness.backend, section)
    changes = ChangesConfig(enabled=True, database=tmp_path / "changes.db")
    tools_changes.enable(harness.backend, changes)
    tools_article.enable(harness.backend, ArticleDraftsConfig(enabled=True))
    harness.with_replies()
    return harness


#: The kind ``article`` of ``write_note``, off by default.
ARTICLES = 230


def _size(h: SearchHarness) -> int:
    tools = run_sync(list_tools(h.server))
    return sum(len(t.description or "") + len(json.dumps(t.input_schema)) for t in tools)


def test_a_description_has_no_indentation_of_the_code(h: SearchHarness) -> None:
    async def tool() -> str:
        return ""

    # as Python 3.11 and 3.12 keep it
    tool.__doc__ = "First line.\n\n        Second line.\n        "
    assert _offered(h.backend, tool, True).description == "First line.\n\nSecond line."


def test_the_tools_and_their_texts_stay_small(h: SearchHarness) -> None:
    tools = run_sync(list_tools(h.server))
    assert {tool.name for tool in tools} == ALL
    size = _size(h)
    # 200: ticket changes, off by default. 80: the part other_tickets.
    # 140: open_for_writing. 370: the next action of a triage.
    # 140: several wordings in the knowledge search.
    assert size < 10_000 + 200 + 80 + 140 + 370 + 140 + ARTICLES
    assert len(str(h.server.instructions)) < 4096


def test_draft_articles_cost_little_and_nothing_while_they_are_off(h: SearchHarness) -> None:
    with_articles = _size(h)
    h.backend.article_drafts = None
    h.server = build_server(h.backend)
    assert 0 < with_articles - _size(h) < ARTICLES


def test_no_name_of_a_tool_may_stand_in_a_reply(h: SearchHarness) -> None:
    """A new tool must be added to the core's list."""
    names = {tool.name for tool in run_sync(list_tools(h.server))}
    assert all(TOOL_NAME.fullmatch(name) for name in {*names, *steps.OLD_NAMES})


def test_the_most_used_tools_are_marked_as_always_loaded(h: SearchHarness) -> None:
    marked = {t.name for t in run_sync(list_tools(h.server)) if (t.meta or {}).values()}
    assert marked == set(ALWAYS_LOADED) == {"read_ticket", "find_tickets", "search_knowledge"}


def test_only_reading_tools_say_that_they_change_nothing(h: SearchHarness) -> None:
    tools = run_sync(list_tools(h.server))
    reading = {t.name for t in tools if t.annotations and t.annotations.read_only_hint}
    assert reading == set(ALWAYS_LOADED)


def test_all_parts_come_from_one_read_of_the_ticket(
    h: SearchHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[str] = []
    original = h.adapter.get_ticket_bundle

    async def counted(*args: Any, **more: Any) -> Any:
        reads.append("ticket")
        return await original(*args, **more)

    monkeypatch.setattr(h.adapter, "get_ticket_bundle", counted)
    # The fake helpdesk opens other tickets to list them; this ticket is still read once.
    parts = [part for part in tools_ticket.PARTS if part != "other_tickets"]
    result = h.ok("read_ticket", {"ticket_id": "t101", "parts": parts})
    assert reads == ["ticket"]
    assert all(result[part] for part in parts) and not result["not_available"]


def test_a_part_that_fails_is_named_and_the_others_arrive(
    h: SearchHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> Any:
        raise RuntimeError("FAKE_secret detail")

    monkeypatch.setitem(tools_ticket.PARTS, "times", broken)
    result = h.ok("read_ticket", {"ticket_id": "t101"})
    assert result["messages"] and result["times"] is None
    assert result["not_available"]["times"].startswith("INTERNAL_ERROR")
    assert "FAKE_secret" not in json.dumps(result)
    alone = h.call("read_ticket", {"ticket_id": "t101", "parts": ["times"]})
    assert alone.is_error and "INTERNAL_ERROR" in text_of(alone)


def test_no_part_at_all_is_refused(h: SearchHarness) -> None:
    result = h.call("read_ticket", {"ticket_id": "t101", "parts": []})
    assert result.is_error and "NO_PARTS" in text_of(result)


@pytest.mark.parametrize("kind", [kind for kind in CONTENT if kind != "handover"])
def test_the_fields_of_another_kind_are_refused_and_named(h: SearchHarness, kind: str) -> None:
    other = "text" if kind not in ("note", "article") else "summary"
    content = {**CONTENT[kind], other: "x"}
    args = {"ticket_id": "t101", "kind": kind, "content": content, "correlation_id": "c1"}
    result = h.call("write_note", args)
    said = text_of(result)
    assert result.is_error and "WRONG_CONTENT" in said and "nothing was written" in said
    assert f"{other}: belongs to kind" in said
    assert all(field in said for field in tools_note.FIELDS[kind])  # type: ignore[index]


@pytest.mark.parametrize("kind", ["note", "draft", "second_level", "article"])
def test_a_note_needs_the_ticket_to_be_read_first(h: SearchHarness, kind: str) -> None:
    args = {"ticket_id": "t101", "kind": kind, "content": CONTENT[kind]}
    result = h.call("write_note", args)
    assert result.is_error and "CORRELATION_ID_MISSING" in text_of(result)
    assert "read_ticket without parts" in text_of(result)


def test_a_ticket_reaches_a_person_without_having_been_read(h: SearchHarness) -> None:
    args = {"ticket_id": "t101", "kind": "handover", "content": CONTENT["handover"]}
    assert not h.call("write_note", args).is_error


def test_numbers_are_never_for_one_page_only(h: SearchHarness) -> None:
    result = h.call("find_tickets", {"count_by": "status", "cursor": "x"})
    assert result.is_error and "INVALID_FILTER" in text_of(result)


def test_what_is_switched_off_is_not_offered(tmp_path: Path) -> None:
    plain = SearchHarness(tmp_path)
    plain.server = build_server(plain.backend)
    tools = {t.name: t.input_schema["properties"] for t in run_sync(list_tools(plain.server))}
    assert tools.keys() == {"read_ticket", "find_tickets", "search_knowledge", "write_note"}
    parts = tools["read_ticket"]["parts"]["items"]["enum"]
    assert parts == ["messages", "times", "customer", "history", "values", "other_tickets"]
    assert "note" not in tools["write_note"]["kind"]["enum"]
    refused = plain.call("read_ticket", {"ticket_id": "t101", "parts": ["files"]})
    assert refused.is_error


@pytest.mark.parametrize("part", ["files", "customer", "replies", "times"])
def test_only_who_saw_the_newest_messages_gets_the_id_for_writing(
    h: SearchHarness, part: str
) -> None:
    ticket = {"ticket_id": "t101"}
    first = h.ok("read_ticket", ticket)
    assert first["correlation_id"]
    assert h.ok("read_ticket", {**ticket, "parts": [part]})["correlation_id"] is None
    since = {**ticket, "parts": ["stage"], "since": first["stage"]["since_token"]}
    assert h.ok("read_ticket", since)["correlation_id"] == first["correlation_id"]
    for page, known in ((1, True), (2, False)):
        asked = {**ticket, "parts": ["history", "files"], "page": page}
        assert (h.ok("read_ticket", asked)["correlation_id"] is not None) is known


def test_a_refresh_notices_a_part_that_is_not_read(
    h: SearchHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A conversation was added after the engineer had read the ticket."""
    stage = h.ok("read_ticket", {"ticket_id": "t101"})["stage"]
    load = h.adapter.get_ticket_bundle

    async def with_a_gap(ticket_id: str) -> CanonicalTicketBundle:
        marks = {"is_source_incomplete": True, "unread_note": "TEST"}
        found = (await load(ticket_id)).model_copy(update=marks)
        changed: CanonicalTicketBundle = found.model_copy(update={"untrimmed": None})
        return changed

    monkeypatch.setattr(h.adapter, "get_ticket_bundle", with_a_gap)
    asked = {"ticket_id": "t101", "parts": ["stage"], "since": stage["since_token"]}
    assert h.ok("read_ticket", asked)["stage"]["changed"] is True


def test_nothing_changed_is_not_enough_without_the_messages(h: SearchHarness) -> None:
    ticket = {"ticket_id": "t101", "parts": ["stage"]}
    token = h.ok("read_ticket", ticket)["stage"]["since_token"]
    for _ in range(2):
        again = h.ok("read_ticket", {**ticket, "since": token})
        assert again["stage"]["changed"] is False and again["correlation_id"] is None
        token = again["stage"]["since_token"]
    forged = "3" + token[1:]
    assert h.ok("read_ticket", {**ticket, "since": forged})["correlation_id"] is None


def test_the_id_comes_again_in_a_long_chat_and_for_parts_in_any_order(h: SearchHarness) -> None:
    ticket = {"ticket_id": "t101"}
    first = h.ok("read_ticket", {**ticket, "parts": ["stage", "messages"]})
    token = first["stage"]["since_token"]
    for _ in range(3):
        again = h.ok("read_ticket", {**ticket, "parts": ["stage"], "since": token})
        assert again["correlation_id"] == first["correlation_id"]
        token = again["stage"]["since_token"]


def test_since_does_not_switch_on_the_support_chat(tmp_path: Path) -> None:
    assert "stage" not in tools_ticket.Asked(since="t").names(())


def test_a_refused_hand_over_leaves_a_trace(h: SearchHarness) -> None:
    outcome = h.ok(
        "write_note",
        {"ticket_id": "t101", "kind": "handover", "content": {"summary": "x", "text": "y"}},
    )
    assert outcome["status"] == "REJECTED"
