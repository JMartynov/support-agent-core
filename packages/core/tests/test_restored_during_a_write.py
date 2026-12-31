"""An older main database is restored, while replies and ticket changes in their own files know that
something was being written. "Not sent" and "not applied" must then never be a guess."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, ReplyBench, run
from saf_core.changes.models import ChangeState
from saf_core.replies.models import ReplyRefused, ReplyState
from test_issue102_ticket_changes import Bench


def _copy(source: Path, target: Path) -> None:
    with closing(sqlite3.connect(source)) as old, closing(sqlite3.connect(target)) as new:
        old.backup(new)


class Backup:
    """The main database as it was; ``restore`` brings it back, the other files stay."""

    def __init__(self, bench: Any) -> None:
        self.live = bench.db.path
        self.copy = bench.root / "backup.db"
        _copy(self.live, self.copy)

    def restore(self) -> None:
        _copy(self.copy, self.live)


class Stopped(BaseException):
    """The process ends."""


def _ends(where: Any, name: str, monkeypatch: pytest.MonkeyPatch, *, after: bool) -> None:
    real = getattr(where, name)

    async def ends(*args: Any, **kwargs: Any) -> Any:
        if after:
            await real(*args, **kwargs)
        raise Stopped

    monkeypatch.setattr(where, name, ends)


@pytest.fixture
def replies(tmp_path: Path) -> Iterator[ReplyBench]:
    bench = ReplyBench(tmp_path)
    bench.send(bench.approve(bench.prepare()))  # not the first write of this installation
    bench.wait(60)
    yield bench


def _interrupted_reply(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch, *, sent: bool, restore: bool
) -> Any:
    draft = bench.prepare("Please check the DNS server of your network once more.")
    approval = bench.approve(draft)
    backup = Backup(bench)
    with monkeypatch.context() as patch:
        if sent:
            _ends(bench.adapter, "send_customer_reply", patch, after=True)
        else:
            _ends(bench.ledger, "execute", patch, after=False)
        with pytest.raises(Stopped):
            bench.send(approval)
    if restore:
        backup.restore()
    bench.wait(3600)
    return draft


def test_a_reply_that_is_out_is_never_called_not_sent(
    replies: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = _interrupted_reply(replies, monkeypatch, sent=True, restore=True)
    assert replies.check(draft).state == ReplyState.SENT
    assert len(replies.sent) == 2


def test_a_reply_that_is_not_found_after_a_restore_is_for_a_person(
    replies: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def nothing(_lookup: Any) -> None:
        return None

    draft = _interrupted_reply(replies, monkeypatch, sent=True, restore=True)
    monkeypatch.setattr(replies.adapter, "find_customer_reply", nothing)
    checked = replies.check(draft)
    assert (checked.state, checked.reason) == (ReplyState.AMBIGUOUS, "check_the_helpdesk")
    settled = replies.sender.resolve(draft.reply_id, ALICE, delivered=True)
    assert settled.state == ReplyState.SENT and "settled_by_person" in replies.audit_json()[-1]


def test_a_process_that_stopped_before_sending_is_still_recognised(
    replies: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = _interrupted_reply(replies, monkeypatch, sent=False, restore=False)
    checked = replies.check(draft)
    assert (checked.state, checked.reason) == (ReplyState.NOT_SENT, "interrupted_before_sending")


def test_an_unknown_reply_without_a_record_can_be_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = ReplyBench(tmp_path, faults=("reply_timeout_before_commit",))
    draft = bench.prepare()
    approval = bench.approve(draft)
    backup = Backup(bench)
    assert bench.send(approval).state == ReplyState.UNKNOWN
    backup.restore()
    bench.wait(3600)
    assert bench.check(draft).state == ReplyState.AMBIGUOUS
    bench.sender.resolve(draft.reply_id, ALICE, delivered=False)
    assert bench.prepare().state == ReplyState.PREPARED  # the ticket is free again


@pytest.fixture
def changes(tmp_path: Path) -> Bench:
    return Bench(tmp_path)


def _interrupted_change(
    bench: Bench, monkeypatch: pytest.MonkeyPatch, *, made: bool, restore: bool
) -> str:
    approval = bench.approved()
    (draft,) = bench.records.drafts("t1")
    backup = Backup(bench)
    with monkeypatch.context() as patch:
        if made:
            _ends(bench.adapter, "apply_metadata_change", patch, after=True)
        else:
            _ends(bench.ledger, "execute", patch, after=False)
        with pytest.raises(Stopped):
            bench.apply(approval)
    if restore:
        backup.restore()
    bench.now = bench.now.replace(hour=bench.now.hour + 1)
    return draft.change_id


def test_a_change_that_was_made_is_never_called_not_applied(
    changes: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_id = _interrupted_change(changes, monkeypatch, made=True, restore=True)
    assert run(changes.applier.check(change_id)).state == ChangeState.APPLIED


@pytest.mark.parametrize("made", [True, False])
def test_a_change_that_the_ticket_does_not_show_is_for_a_person(
    changes: Bench, monkeypatch: pytest.MonkeyPatch, made: bool
) -> None:
    """Somebody may have changed the ticket back, or it cannot be read."""

    async def not_seen(_draft: Any) -> bool:
        return False

    change_id = _interrupted_change(changes, monkeypatch, made=True, restore=True)
    monkeypatch.setattr(changes.applier, "is_done", not_seen)
    assert run(changes.applier.check(change_id)).state == ChangeState.AMBIGUOUS
    settled = changes.applier.resolve(change_id, ALICE, applied=made)
    assert settled.state == (ChangeState.APPLIED if made else ChangeState.NOT_APPLIED)


def test_a_change_that_was_never_started_is_still_recognised(
    changes: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    change_id = _interrupted_change(changes, monkeypatch, made=False, restore=False)
    checked = run(changes.applier.check(change_id))
    assert (checked.state, checked.reason) == (
        ChangeState.NOT_APPLIED,
        "interrupted_before_applying",
    )


def test_nothing_is_sent_when_a_restore_could_not_be_noticed(
    replies: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def locked() -> None:
        raise PermissionError

    approval = replies.approve(replies.prepare("Please check the DNS server once more."))
    monkeypatch.setattr(replies.ledger.restore, "restored_at", locked)
    with pytest.raises(Exception, match="PermissionError") as caught:
        replies.send(approval)
    assert not isinstance(caught.value, ReplyRefused) and len(replies.sent) == 1
