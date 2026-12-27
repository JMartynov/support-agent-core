"""Core #117: Claude reports what became of a reply from ``read_ticket``, part ``replies``; there is
no tool of its own for it. The whole way with a simulator is tested in the connectors."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from mcp_testkit import CLEAN, REF, REFUND
from saf_core.replies.models import ReplyState
from saf_core.replies.store import Outcome
from test_h07_reply_tools import ReplyHarness

REASONS = {ReplyState.CANCELLED: "rejected:wrong_tone", ReplyState.SENT: "somebody_wrote_meanwhile"}


@pytest.fixture
def h(tmp_path: Path) -> ReplyHarness:
    found = ReplyHarness(tmp_path, [CLEAN, REFUND])
    assert found.prepare("t_clean")["status"] == "PREPARED"
    return found


@pytest.mark.parametrize("state", [s for s in ReplyState if s != ReplyState.PREPARED])
def test_every_state_is_told_as_it_is_with_its_reason(h: ReplyHarness, state: ReplyState) -> None:
    assert h.backend.replies is not None
    records = h.backend.replies.records
    (draft,) = records.drafts("t_clean")
    reason = REASONS.get(state)
    records.store.settle(draft, Outcome(state, reason), {ReplyState.PREPARED}, REF)
    (told,) = h.ok("read_ticket:replies", {"ticket_id": "t_clean"})["replies"]
    assert (told["reply_id"], told["state"], told["reason"]) == (draft.reply_id, state, reason)
    assert h.ok("read_ticket:replies", {"ticket_id": "t_refund"})["replies"] == []


def test_a_reply_that_nobody_approved_in_time_is_expired(h: ReplyHarness) -> None:
    assert h.backend.replies is not None
    h.backend.replies.records.now = lambda: REF + timedelta(hours=4)
    (told,) = h.ok("read_ticket:replies", {"ticket_id": "t_clean"})["replies"]
    assert told["state"] == "EXPIRED"
