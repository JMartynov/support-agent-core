"""A ticket chat writes only to the ticket it is open for. Reading stays free."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, ClassVar

import pytest
from mcp import Client
from mcp.types import CallToolResult
from mcp_testkit import CLEAN, KNOWLEDGE, REFUND, list_tools, run_sync, text_of, ticket
from saf_adapter_sdk import CanonicalTicketBundle
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core import SafConfig
from saf_mcp_server import chat, server, service, tools_ticket
from saf_mcp_server.auth import McpConfigError, McpSection, load_mcp_section
from saf_mcp_server.server import WRITE_TOOLS, build_backend, build_server
from saf_mcp_server.service import McpBackend
from test_h07_reply_tools import ReplyHarness

MINE, OTHER = "t_clean", "t_second"
CONTENT: dict[str, dict[str, Any]] = {
    "note": {"text": "The connection fails."},
    "draft": {"handoff": {"symptom": "Connection fails", "question_for_l2": "Why?"}},
    "handover": {"reason": "HITL_PAUSE", "summary": "The connection fails."},
    "second_level": {"tags": ["export"]},
}
REPLY = "Please check the DNS entry of the cluster."


@pytest.fixture
def h(tmp_path: Path) -> ReplyHarness:
    second = ticket(OTHER, "Cannot connect", "The connection fails here too.")
    found = ReplyHarness(tmp_path, [CLEAN, second, REFUND])
    found.backend.chat_stages = {}
    found.server = build_server(found.backend)
    return found


def read(h: ReplyHarness, ticket_id: str, *parts: str) -> str:
    """The correlation_id; without ``parts`` the read opens nothing."""
    args = {"ticket_id": ticket_id, **({"parts": ["messages", *parts]} if parts else {})}
    result = h.call("read_ticket", args)
    assert not result.is_error, text_of(result)
    return str((result.structured_content or {})["correlation_id"])


def write(h: ReplyHarness, kind: str, ticket_id: str, ref: str) -> tuple[bool, str]:
    args: dict[str, Any] = {"ticket_id": ticket_id, "correlation_id": ref}
    if kind == "reply":
        result = h.call("prepare_customer_reply", {**args, "text": REPLY})
    else:
        result = h.call("write_note", {**args, "kind": kind, "content": CONTENT[kind]})
    return bool(result.is_error), text_of(result)


def access_records(h: ReplyHarness) -> list[dict[str, Any]]:
    return h.rows(
        "SELECT decision_json FROM audit_trail_decisions WHERE decision_type = 'ticket_access'"
    )


def test_the_kinds_here_are_all_that_write(h: ReplyHarness) -> None:
    tools = {t.name: t for t in run_sync(list_tools(h.server))}
    assert set(tools["write_note"].input_schema["properties"]["kind"]["enum"]) == set(CONTENT)
    writing = {name for name, tool in tools.items() if not tool.annotations.read_only_hint}
    assert writing == {*WRITE_TOOLS, "prepare_customer_reply"}


@pytest.mark.parametrize("kind", [*CONTENT, "reply"])
def test_every_write_to_another_ticket_is_refused(h: ReplyHarness, kind: str) -> None:
    read(h, MINE, "guide")
    other = read(h, OTHER)  # reading a possible duplicate does not open it
    before = len(h.rows("SELECT * FROM workflow_runs"))
    failed, text = write(h, kind, OTHER, other)
    assert failed and "OTHER_TICKET_IS_OPEN" in text and "This call wrote nothing" in text
    assert MINE in text and OTHER in text and "open_for_writing" in text
    assert "UNKNOWN_OUTCOME" in text, "an earlier call may have written"
    assert h.notes(OTHER) == [] and h.rows("SELECT * FROM execution_ledger") == []
    assert len(h.rows("SELECT * FROM workflow_runs")) == before
    (record,) = access_records(h)
    assert "write_to_other_ticket_refused" in record["decision_json"]
    assert OTHER not in record["decision_json"]  # any text that the model typed


@pytest.mark.parametrize("kind", [*CONTENT, "reply"])
def test_the_open_ticket_can_be_written(h: ReplyHarness, kind: str) -> None:
    ref = read(h, MINE, "stage")
    read(h, OTHER)
    failed, text = write(h, kind, MINE, ref)
    assert not failed and "OTHER_TICKET" not in text


def move_to(h: ReplyHarness, ticket_id: str) -> str:
    """The engineer has asked to work on this ticket."""
    result = h.call("read_ticket", {"ticket_id": ticket_id, "open_for_writing": True})
    assert not result.is_error, text_of(result)
    return str((result.structured_content or {})["correlation_id"])


def prompt(h: ReplyHarness, typed: str) -> None:
    async def ask() -> None:
        async with Client(h.server) as client:
            await client.get_prompt("discuss_ticket", {"ticket_id": typed})

    run_sync(ask())


def moves(h: ReplyHarness) -> list[tuple[str | None, str, str]]:
    found = [json.loads(row["decision_json"]) for row in access_records(h)]
    return [
        (r.get("previous_ticket_id"), r["ticket_id"], r["reasons"][0])
        for r in found
        if r["action"] == "open_ticket_changed"
    ]


def test_the_engineer_moves_on_and_comes_back(h: ReplyHarness) -> None:
    first = read(h, MINE, "guide")
    second = move_to(h, OTHER)
    assert not write(h, "handover", OTHER, second)[0]
    assert write(h, "handover", MINE, first)[0]
    move_to(h, MINE)
    move_to(h, MINE)  # no second move
    assert not write(h, "handover", MINE, first)[0]
    asked = "open_for_writing_set"
    assert moves(h) == [(MINE, OTHER, asked), (OTHER, MINE, asked)]


def test_a_move_is_recorded_although_the_first_ticket_was_never_read(h: ReplyHarness) -> None:
    prompt(h, MINE)
    move_to(h, OTHER)
    assert moves(h) == [(None, OTHER, "open_for_writing_set")]
    prompt(h, "Jane.Doe")
    prompt(h, MINE)
    read(h, MINE)
    assert moves(h)[1:] == [(OTHER, MINE, "engineer_typed")]


def test_the_answer_says_that_the_chat_now_writes_here(h: ReplyHarness) -> None:
    def note(**more: Any) -> Any:
        result = h.call("read_ticket", {"ticket_id": OTHER, **more})
        return (result.structured_content or {}).get("writing")

    assert note() is None and note(parts=["stage"]) is None
    assert f"writes to ticket {OTHER}" in note(open_for_writing=True)
    h.backend.write_only_to_open_ticket = False
    assert note(open_for_writing=True) is None


def test_the_typed_ticket_can_be_written_before_it_was_read(h: ReplyHarness) -> None:
    """A helpdesk whose numbers are its ids: nothing has to be confirmed."""
    ref = read(h, MINE)
    prompt(h, MINE)
    assert not write(h, "handover", MINE, ref)[0]


def test_the_refresh_before_a_note_does_not_open_a_duplicate(h: ReplyHarness) -> None:
    """The guide asks for this refresh before every note, so it cannot be the engineer's wish."""
    prompt(h, MINE)
    read(h, MINE)
    duplicate = h.call("read_ticket", {"ticket_id": OTHER}).structured_content or {}
    token, ref = duplicate["stage"]["since_token"], duplicate["correlation_id"]
    for more in ({"parts": ["stage"], "since": token}, {"since": token}, {"parts": ["guide"]}):
        assert not h.call("read_ticket", {"ticket_id": OTHER, **more}).is_error
    failed, text = write(h, "handover", OTHER, ref)
    assert failed and "OTHER_TICKET_IS_OPEN" in text
    assert h.notes(OTHER) == [] and moves(h) == []


def test_the_prompt_opens_the_ticket_that_the_engineer_typed(h: ReplyHarness) -> None:
    prompt(h, f"#{MINE}")
    assert write(h, "handover", OTHER, read(h, OTHER))[0]
    assert not write(h, "handover", MINE, read(h, MINE))[0]


def test_a_prompt_for_the_next_ticket_moves_on_when_it_is_read(h: ReplyHarness) -> None:
    prompt(h, MINE)
    mine = read(h, MINE)
    prompt(h, "Jane.Doe")  # pasted by mistake
    failed, _ = write(h, "handover", MINE, mine)
    assert failed and "Jane.Doe" not in str([dict(row) for row in access_records(h)])
    prompt(h, OTHER)
    assert moves(h) == []
    read(h, OTHER)
    assert moves(h) == [(MINE, OTHER, "engineer_typed")]


class Numbered(FakeReplyAdapter):
    """People see 4711; the tools use the id. ``merged``: old id -> the ticket it is in now."""

    merged: ClassVar[dict[str, str]] = {}

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        found = await super().get_ticket_bundle(self.merged.get(ticket_id, ticket_id))
        return found.model_copy(
            update={"number": {MINE: "4711", OTHER: "4712", "4711": "9000"}[found.ticket_id]}
        )


@pytest.fixture
def numbered(tmp_path: Path) -> ReplyHarness:
    second = ticket(OTHER, "Cannot connect", "The connection fails here too.")
    adapter = Numbered(tickets=[CLEAN, second], knowledge=KNOWLEDGE)
    found = ReplyHarness(tmp_path, [CLEAN, second], adapter)
    found.backend.chat_stages = {}
    found.server = build_server(found.backend)
    return found


def test_the_engineer_types_the_number_and_the_tools_use_the_id(numbered: ReplyHarness) -> None:
    prompt(numbered, "#4711")
    assert numbered.call("read_ticket", {"ticket_id": "4711"}).is_error  # no id
    other = read(numbered, OTHER)
    assert write(numbered, "handover", OTHER, other)[0], "not the typed ticket"
    mine = read(numbered, MINE)
    assert not write(numbered, "handover", MINE, mine)[0]
    assert write(numbered, "handover", OTHER, other)[0]
    assert moves(numbered) == [], "it is the same ticket"


def test_an_id_that_was_typed_on_purpose_needs_one_confirmation(numbered: ReplyHarness) -> None:
    prompt(numbered, MINE)
    mine = read(numbered, MINE)
    failed, text = write(numbered, "handover", MINE, mine)
    assert failed and "TICKET_NOT_CONFIRMED" in text and "open_for_writing" in text
    move_to(numbered, MINE)
    assert not write(numbered, "handover", MINE, mine)[0]


FOREIGN = "4711"  # its id is the visible number of the ticket MINE


@pytest.fixture
def collision(tmp_path: Path) -> ReplyHarness:
    foreign = ticket(FOREIGN, "Another customer", "The connection fails too.")
    adapter = Numbered(tickets=[CLEAN, foreign], knowledge=KNOWLEDGE)
    found = ReplyHarness(tmp_path, [CLEAN, foreign], adapter)
    found.backend.chat_stages = {}
    found.server = build_server(found.backend)
    return found


@pytest.mark.parametrize("read_first", [True, False])
@pytest.mark.parametrize("kind", ["handover", "note", "reply"])
def test_a_typed_number_never_opens_the_ticket_with_that_id(
    collision: ReplyHarness, read_first: bool, kind: str
) -> None:
    ref = read(collision, FOREIGN)
    prompt(collision, "#4711")
    if read_first:
        args = {"ticket_id": FOREIGN, "parts": ["messages", "stage"]}
        seen = collision.call("read_ticket", args).structured_content or {}
        assert "4711" in seen["writing"] and "9000" in seen["writing"]
        assert "ask the engineer" in seen["writing"]
    failed, text = write(collision, kind, FOREIGN, ref)
    assert failed and "TICKET_NOT_CONFIRMED" in text and "9000" in text
    assert collision.notes(FOREIGN) == []
    failed, text = write(collision, kind, MINE, "x")
    assert failed and "read_ticket" in text, "read it first"
    mine = read(collision, MINE)
    assert not write(collision, kind, MINE, mine)[0]
    assert write(collision, kind, FOREIGN, ref)[0] and collision.notes(FOREIGN) == []


def test_a_write_that_is_running_does_not_reach_the_foreign_ticket(
    collision: ReplyHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The write reads the helpdesk; meanwhile another call shows the ticket that was meant."""
    prompt(collision, "#4711")
    plain = Numbered.get_ticket_bundle

    async def both() -> CallToolResult:
        gate = asyncio.Event()

        async def slow(self: Numbered, ticket_id: str) -> CanonicalTicketBundle:
            if ticket_id == FOREIGN:
                await gate.wait()
            return await plain(self, ticket_id)

        monkeypatch.setattr(Numbered, "get_ticket_bundle", slow)
        async with Client(collision.server) as client:
            args = {"ticket_id": FOREIGN, "kind": "handover", "content": CONTENT["handover"]}
            running = asyncio.create_task(client.call_tool("write_note", args))
            await asyncio.sleep(0.2)
            await client.call_tool("read_ticket", {"ticket_id": MINE})
            gate.set()
            return await running

    answer = run_sync(both())
    assert answer.is_error and "OTHER_TICKET_IS_OPEN" in text_of(answer)
    assert collision.notes(FOREIGN) == []


def test_two_moves_at_once_name_only_the_open_ticket(
    numbered: ReplyHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both tickets are opened before the first answer is given: only the last one is open."""
    move, answer = McpBackend.move_chat, tools_ticket._answer

    async def both() -> list[CallToolResult]:
        moved: list[str] = []
        both_moved = asyncio.Event()

        def counted(self: McpBackend, ticket_id: str, reason: str) -> None:
            move(self, ticket_id, reason)
            moved.append(ticket_id)
            if len(moved) == 2:
                both_moved.set()

        async def late(*args: Any) -> Any:
            await asyncio.wait_for(both_moved.wait(), 30)
            return await answer(*args)

        monkeypatch.setattr(McpBackend, "move_chat", counted)
        monkeypatch.setattr(tools_ticket, "_answer", late)
        async with Client(numbered.server) as client:
            calls = [
                client.call_tool("read_ticket", {"ticket_id": i, "open_for_writing": True})
                for i in (MINE, OTHER)
            ]
            return list(await asyncio.gather(*calls))

    said = [(r.structured_content or {}).get("writing") for r in run_sync(both())]
    number = {MINE: "4711", OTHER: "4712"}[str(numbered.backend.open_chat_ticket)]
    assert said.count(None) == 1 and any(text and number in text for text in said)


def test_a_merge_of_an_unconfirmed_ticket_opens_nothing(
    collision: ReplyHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt(collision, "4711")
    monkeypatch.setattr(Numbered, "merged", {FOREIGN: MINE})
    assert collision.call("read_ticket", {"ticket_id": FOREIGN}).is_error
    assert collision.backend.typed_ticket == "4711"


@pytest.mark.parametrize("typed", ["4711"])
def test_after_a_merge_the_remaining_ticket_is_the_open_one(
    numbered: ReplyHarness, monkeypatch: pytest.MonkeyPatch, typed: str
) -> None:
    prompt(numbered, typed)
    read(numbered, MINE)
    monkeypatch.setattr(Numbered, "merged", {MINE: OTHER})
    refused = numbered.call("read_ticket", {"ticket_id": MINE})
    assert "OTHER_TICKET_ID" in text_of(refused)
    assert not write(numbered, "handover", OTHER, read(numbered, OTHER))[0]
    assert moves(numbered) == [(MINE, OTHER, "merged")]


def test_without_an_open_chat_nothing_changes(h: ReplyHarness) -> None:
    """Also after a restart of the server: the next refresh opens the ticket again."""
    refs = {t: read(h, t) for t in (MINE, OTHER)}
    assert not any(write(h, "handover", t, ref)[0] for t, ref in refs.items())


def test_it_can_be_switched_off(h: ReplyHarness) -> None:
    h.backend.write_only_to_open_ticket = False
    read(h, MINE, "guide")
    assert not write(h, "handover", OTHER, read(h, OTHER))[0]


def test_a_failed_read_opens_nothing(h: ReplyHarness) -> None:
    ref = read(h, MINE, "stage")
    assert h.call("read_ticket", {"ticket_id": "t_absent", "parts": ["stage"]}).is_error
    assert not write(h, "handover", MINE, ref)[0]


def test_a_ticket_that_cannot_be_processed_still_reaches_a_person(
    h: ReplyHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its read is an error that asks for a hand-over, so it has to be the open ticket."""
    read(h, OTHER)
    whole = service._ticket_view

    def fails(bundle: CanonicalTicketBundle, gateway: Any) -> Any:
        if bundle.ticket_id == OTHER:
            raise ValueError("cannot be read")
        return whole(bundle, gateway)

    monkeypatch.setattr(service, "_ticket_view", fails)
    read(h, MINE, "guide")
    refused = h.call("read_ticket", {"ticket_id": OTHER, "open_for_writing": True})
    assert "TICKET_UNREADABLE" in text_of(refused)
    failed, text = write(h, "handover", OTHER, "saf-1")
    assert not failed, text


def _section(chat: dict[str, Any]) -> McpSection:
    raw = {"tenant_id": "t", "support_chat": chat}
    return load_mcp_section(SafConfig.model_validate({"mcp": raw}))


def test_the_setting(h: ReplyHarness, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "load_configured_adapter", lambda _c: h.adapter)
    for setting, expected in (({}, True), ({"write_only_to_open_ticket": False}, False)):
        section = _section(setting).model_copy(update={"database": tmp_path / "mcp.db"})
        config = SafConfig.model_validate({"adapter": {"plugin": "x"}})
        assert build_backend(config, section).write_only_to_open_ticket is expected
    for bad in (None, "no", 0):
        with pytest.raises(McpConfigError, match="write_only_to_open_ticket"):
            _section({"write_only_to_open_ticket": bad})


def test_the_prompt_looks_a_number_up_before_it_reads() -> None:
    """What the engineer typed can be the id of another ticket."""
    opening = chat.prompt_text("4711", ["find_tickets", "read_ticket"]).split("\n")[0]
    assert opening.index("find_tickets") < opening.index("read_ticket")
    assert "find_tickets" not in chat.prompt_text("4711", ["read_ticket"]).split("\n")[0]
