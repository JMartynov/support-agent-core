"""A ticket outside the scopes and one that does not exist give the same answer from every tool, so
nobody learns which ids exist. The real reason is in the audit trail only."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, list_tools, run_sync, text_of, ticket
from saf_core.attachments import AttachmentStore
from saf_core.reliability import AuditTrailWriter
from saf_mcp_server import attachments
from saf_mcp_server.server import build_server
from test_h07_reply_tools import ReplyHarness

HIDDEN, MISSING = "t_hidden", "t_absent"
SUBJECT = "Invoice for the marmalade order"
NOTE = {"text": "The export stops.", "correlation_id": "saf-1"}
FILE = {"file_id": "f_1"}
REASONS = ("acl_scope_denied", "outside", "does not exist", "enterprise_billing")
#: What each tool needs besides the ticket.
ARGUMENTS: dict[str, dict[str, Any]] = {
    "write_note:note": NOTE,
    "prepare_customer_reply": NOTE,
    "write_note:draft": {
        "content": {"handoff": {"symptom": "Stops", "question_for_l2": "Why?"}},
        "correlation_id": "saf-1",
    },
    "write_note:second_level": {
        "content": {"tags": ["export"]},
        "correlation_id": "saf-1",
    },
    "write_note:handover": {"reason": "HITL_PAUSE", "content": {"summary": "Stops."}},
    "open_ticket_file": FILE,
}


@pytest.fixture
def h(tmp_path: Path) -> ReplyHarness:
    """A server with every optional tool, and one ticket outside its scopes."""
    hidden = ticket(HIDDEN, SUBJECT, "Seat count?", acl_scope="enterprise_billing")
    found = ReplyHarness(tmp_path, [CLEAN, hidden])
    found.backend.chat_stages = {}
    store = AttachmentStore(tmp_path / "files")
    found.backend.attachments = attachments.AttachmentDesk(store, ("closed",), ())
    found.server = build_server(found.backend)
    return found


def ticket_tools(h: ReplyHarness) -> list[str]:
    """Every tool with a ticket, and every part and kind of it."""
    found = []
    for tool in run_sync(list_tools(h.server)):
        fields = tool.input_schema["properties"]
        if "ticket_id" in fields:
            details = fields.get("parts", {}).get("items") or fields.get("kind") or {}
            found += [f"{tool.name}:{one}" for one in details.get("enum", [])] or [tool.name]
    return found


def answer(h: ReplyHarness, tool: str, ticket_id: str) -> tuple[bool, str]:
    result = h.call(tool, {"ticket_id": ticket_id, **ARGUMENTS.get(tool, {})})
    return bool(result.is_error), text_of(result).replace(ticket_id, "ID")


def records(h: ReplyHarness) -> list[dict[str, Any]]:
    conn = h.backend.db.connect("ledger")
    try:
        rows = conn.execute(
            "SELECT decision_json FROM audit_trail_decisions "
            "WHERE decision_type = 'ticket_access' ORDER BY rowid"
        ).fetchall()
    finally:
        conn.close()
    return [json.loads(row[0]) for row in rows]


def test_every_tool_answers_alike(h: ReplyHarness) -> None:
    tools = ticket_tools(h)
    assert set(ARGUMENTS) < set(tools) and "read_ticket:stage" in tools
    for tool in tools:
        hidden, missing = answer(h, tool, HIDDEN), answer(h, tool, MISSING)
        assert hidden == missing, tool
        assert hidden[0] and "NOT_FOUND" in hidden[1] and "you may not see it" in hidden[1], tool
        assert "acl_scopes" in hidden[1] and "audit trail" in hidden[1], "help for both cases"
        assert not any(word in hidden[1] for word in REASONS), "the reason is for the operator"
    assert h.notes(HIDDEN) == [] and h.adapter.reply_posts == 0


def test_the_reason_is_in_audit_and_log_without_text(
    h: ReplyHarness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        answer(h, "read_ticket:messages", HIDDEN)
        answer(h, "read_ticket:messages", MISSING)
    hidden, missing = records(h)
    assert hidden["reasons"] == ["acl_scope_denied"] and hidden["ticket_id"] == HIDDEN
    assert missing["reasons"] == ["not_found"] and "ticket_id" not in missing
    assert "acl_scope_denied" in caplog.text and SUBJECT not in caplog.text + str(hidden)


def test_a_failed_record_makes_no_difference(
    h: ReplyHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*_: object, **__: object) -> str:
        raise RuntimeError("disk full")

    monkeypatch.setattr(AuditTrailWriter, "append", fails)
    tool = "read_ticket:times"
    assert answer(h, tool, HIDDEN) == answer(h, tool, MISSING)
