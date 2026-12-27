"""Issue #97: a ticket that this engineer worked on is gone. Open work ends, the answer is clear."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, REF, text_of
from saf_adapter_sdk import NotFoundError, TransientNetworkError
from saf_core.replies.models import ReplyState
from test_h01_ledger import GOOD_PROPOSAL, PROPOSE
from test_h07_reply_tools import ReplyHarness

READ = ("read_ticket:messages", {"ticket_id": "t_clean"})


@pytest.fixture
def h(tmp_path: Path) -> ReplyHarness:
    found = ReplyHarness(tmp_path, [CLEAN])
    found.backend.confirm_gone_sec = 0
    return found


def with_open_work(h: ReplyHarness, *, ambiguous: bool = True) -> str:
    """A reply that waits for approval, and a note whose outcome is unknown."""
    reply = h.prepare("t_clean")["reply"]["reply_id"]
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"})
    h.adapter.faults.append("write_timeout_before_commit")
    args = {"content": GOOD_PROPOSAL, "correlation_id": h.correlation_id("t_clean")}
    if ambiguous:
        h.ok(PROPOSE, {"ticket_id": "t_clean", **args})
        h.backend.now = lambda: REF + timedelta(minutes=5)
    note = h.ok(PROPOSE, {"ticket_id": "t_clean", **args})
    assert note["status"] == "UNKNOWN_OUTCOME"
    return str(reply)


def statuses(h: ReplyHarness) -> list[str]:
    return [str(r["status"]) for r in h.rows("SELECT status FROM execution_ledger")]


def state(h: ReplyHarness, reply: str) -> str:
    assert h.backend.replies is not None
    return str(h.backend.replies.records.draft(reply).state)


def refusal(h: ReplyHarness) -> str:
    result = h.call(*READ)
    assert result.is_error
    return text_of(result)


def audits(h: ReplyHarness, kind: str) -> list[dict[str, Any]]:
    sql = f"SELECT decision_json FROM audit_trail_decisions WHERE decision_type = '{kind}'"  # noqa: S608
    return [json.loads(r["decision_json"]) for r in h.rows(sql)]


@pytest.mark.parametrize("ambiguous", [True, False])
def test_open_work_ends_with_the_ticket(h: ReplyHarness, ambiguous: bool) -> None:
    reply = with_open_work(h, ambiguous=ambiguous)
    posts = h.adapter.post_calls
    h.adapter._tickets.clear()
    said = refusal(h)
    assert "NOT_FOUND" in said and "no longer available" in said and "2 open notes" in said
    assert state(h, reply) == ReplyState.CANCELLED and statuses(h) == ["FAILED"]
    [note] = audits(h, "ticket_unavailable")
    assert (note["ticket_id"], note["reasons"]) == ("t_clean", ["note_outcome_unknown"])
    assert audits(h, "customer_reply")[-1]["reasons"] == ["ticket_unavailable"]
    assert (h.adapter.post_calls, h.adapter.reply_posts) == (posts, 0)
    again = refusal(h)
    assert "no longer available" in again and "were ended" not in again
    assert len(audits(h, "ticket_unavailable")) == 1


def test_access_lost_ends_it_as_well(h: ReplyHarness) -> None:
    reply = with_open_work(h)
    h.adapter._tickets["t_clean"].raw["acl_scope"] = "enterprise_billing"
    assert "no longer available" in refusal(h)
    assert state(h, reply) == ReplyState.CANCELLED and statuses(h) == ["FAILED"]


@pytest.mark.parametrize("fault", [NotFoundError, TransientNetworkError])
def test_one_failed_read_ends_nothing(
    h: ReplyHarness, monkeypatch: pytest.MonkeyPatch, fault: type[Exception]
) -> None:
    reply = with_open_work(h)
    real, failures = h.adapter.get_ticket_bundle, [fault("fault")]

    async def fails_once(ticket_id: str) -> object:
        if failures:
            raise failures.pop()
        return await real(ticket_id)

    monkeypatch.setattr(h.adapter, "get_ticket_bundle", fails_once)
    h.call(*READ)
    assert not failures
    assert state(h, reply) == ReplyState.PREPARED and statuses(h) == ["AMBIGUOUS"]


def test_one_read_without_access_ends_nothing(
    h: ReplyHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    reply = with_open_work(h)
    real, reads = h.adapter.get_ticket_bundle, []

    async def hidden_once(ticket_id: str) -> object:
        reads.append(ticket_id)
        bundle = await real(ticket_id)
        return bundle.model_copy(update={"acl_scope": "other"}) if len(reads) == 1 else bundle

    monkeypatch.setattr(h.adapter, "get_ticket_bundle", hidden_once)
    assert not h.call(*READ).is_error and len(reads) >= 2
    assert state(h, reply) == ReplyState.PREPARED and statuses(h) == ["AMBIGUOUS"]


def test_work_without_a_name_is_not_ended(h: ReplyHarness) -> None:
    """Such a record can be one of the automatic runner."""
    h.backend.auth = h.backend.auth.model_copy(update={"staff_ref": None})
    reply = with_open_work(h)
    h.adapter._tickets.clear()
    assert "or you may not see it" in refusal(h)
    assert state(h, reply) == ReplyState.PREPARED and statuses(h) == ["AMBIGUOUS"]


def test_the_work_of_a_colleague_is_not_told_or_ended(h: ReplyHarness) -> None:
    reply = with_open_work(h)
    h.adapter._tickets.clear()
    h.backend.auth = h.backend.auth.model_copy(update={"staff_ref": "staff_other"})
    assert "or you may not see it" in refusal(h)
    assert state(h, reply) == ReplyState.PREPARED and statuses(h) == ["AMBIGUOUS"]
