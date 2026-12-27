"""The tools and a ticket that the connector could not read completely (adapter-osticket #28)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import Harness, ticket
from saf_adapter_sdk import CanonicalTicketBundle, trim_bundle
from saf_mcp_server.tools_read import NOT_READ
from test_h07_reply_tools import ReplyHarness

MARK = {"is_source_incomplete": True}
#: What the connector says before it trims the ticket, and what it adds afterwards.
CASES: list[tuple[dict[str, Any], dict[str, Any]]] = [
    (MARK, {}),
    ({"older_entries_omitted": 900}, {}),
    ({}, MARK),
]
IDS = ["mark", "count", "mark only in the short ticket"]
Case = tuple[dict[str, Any], dict[str, Any]]
LONG = "How do I export a table? " + "word " * 4000


def _reads_a_part(harness: Harness, monkeypatch: pytest.MonkeyPatch, case: Case) -> None:
    before, after = case
    load = harness.adapter.get_ticket_bundle

    async def changed(ticket_id: str) -> CanonicalTicketBundle:
        bundle = await load(ticket_id)
        short = trim_bundle((bundle.untrimmed or bundle).model_copy(update=before))
        return short.model_copy(update=after)

    monkeypatch.setattr(harness.adapter, "get_ticket_bundle", changed)


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_a_note_waits_for_a_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: Case
) -> None:
    harness = Harness(tmp_path, [ticket("t1", "Export", LONG)])
    _reads_a_part(harness, monkeypatch, case)
    bundle = harness.ok("read_ticket:messages", {"ticket_id": "t1"})
    assert str(bundle["not_read"]).startswith(NOT_READ)
    args = {
        "ticket_id": "t1",
        "correlation_id": bundle["correlation_id"],
        "content": {"triage": {"topic": "general", "summary": "A question."}},
    }
    outcome = harness.ok("write_note:draft", args)
    assert outcome["status"] == "HITL_PAUSE" and outcome["reasons"] == ["ticket_incomplete"]
    report = harness.ok("read_ticket:times", {"ticket_id": "t1"})
    assert report["stop_topics"] == ["ticket_incomplete"]


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_no_customer_reply_is_prepared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: Case
) -> None:
    harness = ReplyHarness(tmp_path, [ticket("t1", "Export", LONG)])
    _reads_a_part(harness, monkeypatch, case)
    out = harness.prepare("t1")
    assert out["status"] == "HANDED_OVER" and out["reasons"] == ["ticket_incomplete"]
    assert harness.backend.replies is not None and harness.backend.replies.status("t1") == []
