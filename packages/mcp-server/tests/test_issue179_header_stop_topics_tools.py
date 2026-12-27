"""Issue #179 in the tools: a request in a left-out mail header stops an internal note."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import Harness, ticket
from saf_mcp_server.service import TicketView
from test_h07_reply_tools import ReplyHarness

HEADER = "Please see below.\nFrom: Anna <anna@example.test>\nSubject: {}\n\n{}"
REFUND = HEADER.format("I want a refund", "The export stops.")
SPLIT = HEADER.format("My account", "Please delete it.")
WROTE = "On Monday Anna wrote: I want a refund\n> hello\n\nThe export stops."
CASES = [
    (REFUND, "stop_topic:billing_refund"),
    (SPLIT, "stop_topic:gdpr_delete"),
    (WROTE, "stop_topic:billing_refund"),
]


def note(tmp_path: Path, body: str) -> tuple[dict[str, Any], dict[str, Any]]:
    harness = Harness(tmp_path, [ticket("t1", "Export", body)])
    bundle = harness.ok("read_ticket:messages", {"ticket_id": "t1"})
    args = {
        "ticket_id": "t1",
        "correlation_id": bundle["correlation_id"],
        "content": {"triage": {"topic": "general", "summary": "A question."}},
    }
    outcome = harness.ok("write_note:draft", args)
    return dict(harness.ok("read_ticket:times", {"ticket_id": "t1"})), dict(outcome)


@pytest.mark.parametrize(("body", "reason"), CASES)
def test_a_note_waits_for_a_person(tmp_path: Path, body: str, reason: str) -> None:
    facts, outcome = note(tmp_path, body)
    assert outcome["status"] == "HITL_PAUSE" and reason in outcome["reasons"]
    assert facts["stop_topics"] == [reason.partition(":")[2]]


def test_an_ordinary_forwarded_mail_stops_no_note(tmp_path: Path) -> None:
    facts, outcome = note(tmp_path, HEADER.format("Export", "The export stops."))
    assert outcome["status"] != "HITL_PAUSE" and facts["stop_topics"] == []


@pytest.mark.parametrize(("body", "reason"), CASES)
def test_a_customer_reply_is_stopped_as_before(tmp_path: Path, body: str, reason: str) -> None:
    out = ReplyHarness(tmp_path, [ticket("t1", "Export", body)]).prepare("t1")
    assert out["status"] == "HANDED_OVER" and reason in out["reasons"]


def test_the_header_is_not_in_the_repr_of_the_view() -> None:
    assert "quoted_text" not in {f.name for f in dataclasses.fields(TicketView) if f.repr}
