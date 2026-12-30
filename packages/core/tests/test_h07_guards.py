"""Every approval guard on its own, where another layer would also refuse."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, SCRIPTED, TENANT, ReplyBench, reply_ticket, run
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.replies import ReplyRefused, ReplyState
from saf_core.replies.approvers import ScriptedApprover
from saf_core.replies.store import OwnNote


@pytest.fixture
def bench(tmp_path: Path) -> ReplyBench:
    return ReplyBench(tmp_path / "a")


def refused(call: Any, *args: Any) -> tuple[str, ...]:
    with pytest.raises(ReplyRefused) as info:
        call(*args)
    return info.value.reasons


def test_h07_tc_30_approver_id_must_match_even_with_the_same_key(bench: ReplyBench) -> None:
    approval = bench.approve(bench.prepare())
    same_key = replace(ALICE, approver_id="staff_other")
    assert refused(bench.send, approval, same_key) == ("approval_not_valid",)


@pytest.mark.parametrize(
    ("field", "reason"),
    [
        ("thread_ref", "thread_changed"),
        ("recipient_ref", "recipient_changed"),
        ("after_message_ref", "new_message"),
    ],
)
def test_h07_tc_31_changed_target_alone_cancels(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch, field: str, reason: str
) -> None:
    approval = bench.approve(bench.prepare())
    context = run(bench.adapter.get_reply_context("t1"))

    async def changed(_ticket_id: str, _own_notes: Any) -> Any:
        return context.model_copy(update={field: "other"})

    calls: list[Any] = []

    async def spy(request: Any) -> Any:
        calls.append(request)

    monkeypatch.setattr(bench.adapter, "get_reply_context", changed)
    monkeypatch.setattr(bench.adapter, "send_customer_reply", spy)
    assert refused(bench.send, approval) == (reason,)
    assert calls == []


def test_h07_tc_32_approval_that_expires_during_the_checks(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    approval = bench.approve(bench.prepare())
    consume = bench.store.consume

    def slow(*args: Any) -> None:
        consume(*args)
        bench.wait(bench.replies.approval_ttl_sec)

    monkeypatch.setattr(bench.store, "consume", slow)
    assert refused(bench.send, approval) == ("approval_expired",)
    assert bench.adapter.reply_posts == 0


def test_h07_tc_33_core_refuses_a_scripted_send_before_calling_the_adapter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter = FakeReplyAdapter(tickets=[reply_ticket()], test_recipients=["contact_a"])
    bench = ReplyBench(tmp_path / "a", adapter=adapter, config=SCRIPTED)
    scripted = ScriptedApprover(bench.replies)
    approval = bench.approve(bench.prepare(), scripted)
    adapter.test_recipients.clear()
    calls: list[Any] = []

    async def spy(request: Any) -> Any:
        calls.append(request)

    monkeypatch.setattr(adapter, "send_customer_reply", spy)
    assert refused(bench.send, approval, scripted) == ("not_a_test_target",)
    assert calls == []


def test_h07_tc_34_an_approval_is_consumed_once_at_the_store(bench: ReplyBench) -> None:
    draft = bench.prepare()
    approval = bench.store.approval(TENANT, bench.approve(draft))
    assert approval is not None
    bench.sql("UPDATE reply_approvals SET used = 1")  # another process was faster
    assert refused(bench.store.consume, approval, bench.now) == ("approval_already_used",)
    assert bench.records.draft(draft.reply_id).state == ReplyState.PREPARED


def test_h07_tc_35_notes_on_another_ticket_do_not_explain_a_version(bench: ReplyBench) -> None:
    bench.store.record_own_note(TENANT, "t2", OwnNote("n1", "v1", "v2", bench.now))
    assert "v2" in bench.store.after_own_notes(TENANT, "t2", "v1")
    assert "v2" not in bench.store.after_own_notes(TENANT, "t1", "v1")
    assert "v2" not in bench.store.after_own_notes("other", "t2", "v1")
