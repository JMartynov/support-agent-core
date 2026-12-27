"""Issue #97, the approver's side: a prepared reply ends with its ticket."""

from __future__ import annotations

from pathlib import Path

import pytest
from h07_testkit import ReplyBench, run
from saf_adapter_sdk import NotFoundError, TransientNetworkError
from saf_core import gone
from saf_core.replies.models import ReplyState


@pytest.fixture
def bench(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ReplyBench:
    async def no_pause(_seconds: float) -> None:
        return None

    monkeypatch.setattr(gone.asyncio, "sleep", no_pause)
    return ReplyBench(tmp_path / "a")


@pytest.mark.parametrize("approved", [False, True])
def test_a_reply_ends_with_its_ticket(bench: ReplyBench, approved: bool) -> None:
    draft = bench.prepare()
    approval = bench.approve(draft) if approved else None
    bench.adapter._tickets.clear()
    with pytest.raises(NotFoundError):
        if approval:
            bench.send(approval)
        else:
            run(bench.sender.review(draft.reply_id))
    ended = bench.records.draft(draft.reply_id)
    assert (ended.state, ended.reason, ended.text) == (
        ReplyState.CANCELLED,
        "ticket_unavailable",
        None,
    )
    assert bench.adapter.reply_posts == 0


def test_a_missing_thread_of_an_existing_ticket_ends_nothing(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = bench.prepare()

    async def no_thread(*_: object) -> object:
        raise NotFoundError("thread")

    monkeypatch.setattr(bench.adapter, "get_reply_context", no_thread)
    with pytest.raises(NotFoundError):
        run(bench.sender.review(draft.reply_id))
    assert bench.records.draft(draft.reply_id).state == ReplyState.PREPARED


@pytest.mark.parametrize("fault", [NotFoundError, TransientNetworkError])
def test_one_failed_read_ends_nothing(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch, fault: type[Exception]
) -> None:
    draft = bench.prepare()
    real, failures = bench.adapter.get_reply_context, [fault("fault")]

    async def fails_once(*args: object) -> object:
        if failures:
            raise failures.pop()
        return await real(*args)

    monkeypatch.setattr(bench.adapter, "get_reply_context", fails_once)
    if fault is NotFoundError:
        run(bench.sender.review(draft.reply_id))
    else:
        with pytest.raises(TransientNetworkError):
            run(bench.sender.review(draft.reply_id))
    assert bench.records.draft(draft.reply_id).state == ReplyState.PREPARED
