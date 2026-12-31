"""No connection was opened: the write is not unclear, and nothing is sent again by itself."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from core_testkit import Harness, rule_based, ticket
from h07_testkit import TEXT, ReplyBench
from saf_core.reliability import LedgerStatus
from saf_core.replies.models import ReplyRefused, ReplyState


def refused(call: Callable[..., object], *args: object) -> tuple[str, ...]:
    with pytest.raises(ReplyRefused) as found:
        call(*args)
    return found.value.reasons


CASE = ticket("t_one", "Export hangs", "The export hangs since today.")


def test_a_reply_goes_back_and_needs_a_new_approval(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", faults=("write_not_sent",))
    draft = bench.prepare()
    approval = bench.approve(draft)
    assert refused(bench.send, approval) == ("WriteNotSentError",)
    assert bench.sent == [] and bench.adapter.reply_posts == 0
    assert bench.records.draft(draft.reply_id).state == ReplyState.PREPARED
    assert refused(bench.send, approval) == ("approval_already_used",)
    assert bench.send(bench.approve(draft)).state == ReplyState.SENT
    assert bench.sent == [TEXT]


def test_an_error_while_sending_stays_unclear(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", faults=("reply_timeout_before_commit", "write_not_sent"))
    draft = bench.prepare()
    bench.adapter.faults.remove("write_not_sent")
    bench.send(bench.approve(draft))
    state = bench.records.draft(draft.reply_id).state
    assert state not in (ReplyState.PREPARED, ReplyState.SENT, ReplyState.NOT_SENT)
    bench.adapter.faults.append("write_not_sent")  # a later attempt says nothing about the first
    assert refused(bench.approve, draft)
    assert bench.records.draft(draft.reply_id).state == state


@pytest.mark.parametrize("fault", ["write_not_sent"])
def test_a_note_of_the_run_failed_and_is_not_unclear(tmp_path: Path, fault: str) -> None:
    h = Harness(tmp_path, [CASE], llm=rule_based(), faults=[fault])
    out = h.run("t_one")
    assert out.outcome == "FAILED" and h.adapter.post_calls == 0
    assert h.rows("SELECT status FROM execution_ledger")[0]["status"] == LedgerStatus.FAILED
