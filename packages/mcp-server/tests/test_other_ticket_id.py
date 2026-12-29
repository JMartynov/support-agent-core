"""After a merge the helpdesk answers an old id with another ticket: every tool wants its id."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import KNOWLEDGE, text_of, ticket
from saf_adapter_sdk import CanonicalTicketBundle
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from test_h07_reply_tools import ReplyHarness

TOOLS: dict[str, dict[str, Any]] = {
    "read_ticket:messages": {},
    "read_ticket:replies": {},
    "write_note:handover": {"content": {"summary": "x"}},
    "prepare_customer_reply": {"text": "Hello", "correlation_id": "c"},
}


class Merged(FakeReplyAdapter):
    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        return await super().get_ticket_bundle("t2" if ticket_id == "t1" else ticket_id)


def harness(tmp_path: Path, scope: str | None) -> ReplyHarness:
    tickets = [ticket("t2", "Export", "How?", acl_scope=scope)]
    return ReplyHarness(tmp_path, tickets, Merged(tickets=tickets, knowledge=KNOWLEDGE))


@pytest.mark.parametrize("tool", TOOLS)
def test_the_answer_names_the_id_to_use(tmp_path: Path, tool: str) -> None:
    h = harness(tmp_path, None)
    refused = h.call(tool, {"ticket_id": "t1", **TOOLS[tool]})
    said = text_of(refused)
    assert refused.is_error and "OTHER_TICKET_ID" in said and "t2; use that id" in said
    assert h.ok("read_ticket:messages", {"ticket_id": "t2"})["ticket_id"] == "t2"


@pytest.mark.parametrize("tool", TOOLS)
def test_a_hidden_ticket_stays_unknown(tmp_path: Path, tool: str) -> None:
    refused = harness(tmp_path, "secret_scope").call(tool, {"ticket_id": "t1", **TOOLS[tool]})
    said = text_of(refused)
    assert refused.is_error and "NOT_FOUND" in said and "t2" not in said
