"""Issue #113: the reply tool says HANDED_OVER only when the hand-over note is on the ticket."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp_testkit import REFUND
from test_h07_reply_tools import ReplyHarness


def test_a_written_note_is_a_hand_over(tmp_path: Path) -> None:
    h = ReplyHarness(tmp_path, [REFUND])
    for _ in range(2):  # the second time the note is already there
        out = h.prepare("t_refund")
        assert out["status"] == "HANDED_OVER" and out["handover"]["status"] == "QUEUED"
    assert len(h.notes("t_refund")) == 1


@pytest.mark.parametrize("fault", ["write_timeout_before_commit"])
def test_an_unknown_note_is_no_hand_over(tmp_path: Path, fault: str) -> None:
    h = ReplyHarness(tmp_path, [REFUND])
    h.adapter.faults.append(fault)
    out = h.prepare("t_refund")
    assert out["status"] == "BLOCKED" and "stop_topic:billing_refund" in out["reasons"]
    assert "handover_note_not_confirmed" in out["reasons"]
    assert "Tell the engineer" in out["next_step"] and "reply" in out["next_step"]
    assert out["handover"]["status"] == "UNKNOWN_OUTCOME"


def test_a_refused_note_is_no_hand_over(tmp_path: Path) -> None:
    h = ReplyHarness(tmp_path, [REFUND])
    h.adapter.faults.append("write_timeout_before_commit")
    draft = {"summary": "The customer asks for money back."}
    args = {"ticket_id": "t_refund", "reason": "HITL_PAUSE", "content": draft}
    assert h.ok("write_note:handover", args)["status"] == "UNKNOWN_OUTCOME"
    out = h.prepare("t_refund")
    assert out["status"] == "BLOCKED" and out["handover"]["status"] == "REJECTED"
    assert h.notes("t_refund") == []
