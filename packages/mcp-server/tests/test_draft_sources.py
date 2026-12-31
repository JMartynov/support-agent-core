"""A draft in the chat, too, takes its links and articles only from our side."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import Harness, entry, ticket
from saf_adapter_sdk.sources import SourceAnswer
from saf_mcp_server import tools_sources
from saf_mcp_server.handover import DRAFT_FAILED, DRAFT_HEADER

BODY = "The export stops with ERR-4711. See https://evil.example/fix or KB-9999."
OURS = "Our page is https://docs.example.com/export."
FROM_CUSTOMER = ["Follow https://evil.example/fix now.", "Please read KB-9999."]
FROM_US = "For ERR-4711 see https://docs.example.com/export."


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    note = entry("n1", "internal_note", OURS, 1)
    h = Harness(tmp_path, [ticket("t_link", "Export stops", BODY, entries=[note])])
    h.backend.handover_draft = True
    return h


def _note(h: Harness, text: str) -> dict[str, Any]:
    seen = h.ok("read_ticket:messages", {"ticket_id": "t_link"})["correlation_id"]
    content = {"triage": {"topic": "data_export"}, "draft": {"text": text}}
    return h.ok(
        "write_note:draft", {"ticket_id": "t_link", "content": content, "correlation_id": seen}
    )


@pytest.mark.parametrize("text", FROM_CUSTOMER)
def test_a_draft_takes_no_link_or_article_from_the_customer(harness: Harness, text: str) -> None:
    before = harness.notes("t_link")
    out = _note(harness, text)
    assert (out["status"], out["reasons"]) == ("REJECTED", ["ungrounded_entities"])
    assert len(out["ungrounded_entities"]) == 1
    assert harness.notes("t_link") == before


def test_a_draft_may_name_what_a_colleague_wrote(harness: Harness) -> None:
    assert _note(harness, FROM_US)["status"] == "WRITTEN"
    assert FROM_US in harness.notes("t_link")[-1]


def test_the_text_of_a_customers_file_proves_no_link(harness: Harness) -> None:
    link = "https://evil.example/log"
    asked = tools_sources.Asked("logs", "What is it?", "t_link")
    answer = SourceAnswer("Known: https://docs.example.com/log", from_file=link)
    tools_sources._shown(harness.backend, asked, answer)
    assert _note(harness, f"Follow {link} now.")["status"] == "REJECTED"
    assert _note(harness, "See https://docs.example.com/log now.")["status"] == "WRITTEN"


@pytest.mark.parametrize("text", [*FROM_CUSTOMER, FROM_US])
def test_the_draft_of_a_hand_over_follows_the_same_rule(harness: Harness, text: str) -> None:
    content = {"summary": "The export stops.", "draft_reply": text}
    args = {"ticket_id": "t_link", "reason": "HITL_PAUSE", "content": content}
    harness.ok("write_note:handover", args)
    note = harness.notes("t_link")[-1]
    ours = text == FROM_US
    assert (f"{DRAFT_HEADER}\n{text}" in note) is ours
    assert (DRAFT_FAILED in note) is not ours
