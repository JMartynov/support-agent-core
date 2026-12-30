"""The approver file decides, not the object; no right is lost for everybody; deleted rights do not
come back by a confirmation."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, START, TENANT, ReplyBench, register_approvers, reply_ticket, run
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core import AuthContext
from saf_core.changes.models import ChangeState as S
from saf_core.changes.store import Outcome
from saf_core.config import load_config
from saf_core.picture_release import PictureReleaseConfig, ReleaseStore
from saf_core.picture_release.desk import Look, ReleaseDesk
from saf_core.replies.approvers import ApproverFile, PersonApprover
from saf_core.replies.config import load_replies_config
from saf_core.replies.rights import ALL_RIGHTS
from saf_testkit import made_up_pictures as made_up
from test_h07_cli import PASSPHRASE, Install, Terminal
from test_h07_guards import refused
from test_issue28_approver_limits import OTHER, PASS, edit, quick, version_1
from test_issue28_commands import BOB, BY, add_bob, install, refusal
from test_issue102_ticket_changes import Bench as ChangeBench

__all__ = ["install", "quick"]


class Claims(PersonApprover):
    """An object of a program that says it may do everything."""

    rights = ALL_RIGHTS

    def missing(self, _needed: Iterable[str]) -> tuple[str, ...]:
        return ()


STRANGER = Claims("staff_zoe", b"z" * 32)
FALSE_KEY = Claims("staff_alice", b"x" * 32)
WHY = [(STRANGER, "approver_not_registered"), (FALSE_KEY, "approver_rights_not_valid")]


# ------------------------------------------------------------------ 1: the file decides
@pytest.mark.parametrize(("claims", "why"), WHY)
def test_what_the_object_claims_allows_nothing(
    tmp_path: Path, claims: PersonApprover, why: str
) -> None:
    replies = ReplyBench(tmp_path / "replies")
    assert refused(replies.approve, replies.prepare(), claims) == (why,)
    changes = ChangeBench(tmp_path)
    review = run(changes.applier.review(changes.propose()))
    assert refused(changes.applier.approve, review, claims) == (why,)
    desk, look = picture(tmp_path)
    assert refused(desk.release, look, claims) == (why,)
    assert desk.release(look, ALICE).approver_id == "staff_alice"


def picture(root: Path) -> tuple[ReleaseDesk, Look]:
    files = [{"attachment_id": "f1", "filename": "a.png", "mime": "image/png", "size_bytes": 0}]
    adapter = FakeReplyAdapter(
        tickets=[reply_ticket(attachments=files)], test_recipients=["contact_a"]
    )
    adapter.attachment_files = {"f1": made_up.png()}
    config = PictureReleaseConfig(enabled=True, approver_file=register_approvers(root))
    store, auth = ReleaseStore(root / "p.db"), AuthContext(tenant_id=TENANT, acl_scopes=("l1",))
    audit = ReplyBench(root / "bench").records.audit
    desk = ReleaseDesk(adapter, auth, config, store, audit, lambda: START)
    return desk, run(desk.look("t1", "f1"))


# ------------------------------------------------------------------ 4: recording an outcome
def test_recording_the_outcome_of_a_reply_needs_the_right(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    draft = bench.prepare()
    bench.sql("UPDATE reply_drafts SET state = 'AMBIGUOUS'")

    def resolve() -> object:
        return bench.sender.resolve(draft.reply_id, carol, delivered=True)

    carol = carol_with(bench.replies.approver_file, ALL_RIGHTS - {"approve_replies"})
    assert refused(resolve) == ("approver_may_not:approve_replies",)
    assert bench.records.draft(draft.reply_id).state == "AMBIGUOUS"


def test_recording_the_outcome_of_a_change_needs_the_right(tmp_path: Path) -> None:
    b = ChangeBench(tmp_path)
    change = b.propose()
    waiting = b.records.draft(change)
    b.records.store.settle(waiting, Outcome(S.AMBIGUOUS), {S.PREPARED}, b.now)
    carol = carol_with(b.config.approver_file, ["change:group_ref"])
    assert refused(lambda: b.applier.resolve(change, carol, applied=True)) == (
        "approver_may_not:change:status_ref",
    )
    assert b.records.draft(change).state == "AMBIGUOUS"


def carol_with(path: Path, may: Iterable[str]) -> PersonApprover:
    file = ApproverFile(path)
    file.register("staff_carol", OTHER, ALICE, list(may))
    return file.unlock("staff_carol", OTHER)


# ------------------------------------------------------------------ 7: the last look
def test_a_right_that_is_lost_in_the_last_moment_stops_the_reply(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    path = bench.replies.approver_file
    carol = carol_with(path, ["approve_replies"])
    draft = bench.prepare()
    approval = bench.approve(draft, carol)
    at_the_last_look(bench.sender, "_same_settings", path)
    assert refused(bench.send, approval, carol) == ("approver_not_registered",)
    assert bench.sent == [] and bench.adapter.reply_posts == 0
    assert bench.records.draft(draft.reply_id).state == "PREPARED"


def test_a_right_that_is_lost_in_the_last_moment_stops_the_change(tmp_path: Path) -> None:
    b = ChangeBench(tmp_path)
    path = b.config.approver_file
    carol = carol_with(path, ["change:status_ref"])
    approval = b.applier.approve(run(b.applier.review(b.propose())), carol).approval_id
    at_the_last_look(b.applier, "_recheck", path, after=1)  # it is also called at the start
    assert refused(lambda: run(b.applier.apply(approval, carol))) == ("approver_not_registered",)
    assert b.value() == "open" and b.adapter.post_calls == 0


def at_the_last_look(owner: Any, name: str, path: Path, after: int = 0) -> None:
    calls: list[int] = []

    def meanwhile() -> None:
        calls.append(1)
        if len(calls) == after + 1:
            ApproverFile(path).unregister("staff_carol", ALICE)

    setattr(owner, name, meanwhile)


# ------------------------------------------------------------------ 2: every right stays
def test_somebody_always_has_every_right(tmp_path: Path) -> None:
    file = ApproverFile(tmp_path / "approvers.json")
    file.register("staff_a", PASS)
    alice = file.unlock("staff_a", PASS)
    file.register("staff_b", OTHER, alice, ALL_RIGHTS - {"release_pictures"})
    before = file.path.read_bytes()
    reasons = ("nobody_left_with_every_right",)
    assert refused(file.unregister, "staff_a", alice) == reasons
    less = ("staff_a", PASS, ["register_others"], alice)
    assert refused(file.change_rights, *less) == reasons
    assert file.path.read_bytes() == before
    file.change_rights("staff_b", OTHER, ALL_RIGHTS, alice)
    file.unregister("staff_a", alice)


def test_the_first_confirmation_keeps_every_right(tmp_path: Path) -> None:
    """An entry that is not confirmed is no replacement: nobody knows if it will be."""
    file = version_1(tmp_path / "approvers.json", "staff_a", "staff_b")
    fewer = ("staff_a", PASS, ALL_RIGHTS - {"release_pictures"})
    assert refused(file.confirm_rights, *fewer) == ("nobody_left_with_every_right",)
    assert file.stated() == {"staff_a": None, "staff_b": None}
    file.confirm_rights("staff_a", PASS, ALL_RIGHTS)
    alice = file.unlock("staff_a", PASS)
    assert refused(file.unregister, "staff_a", alice) == ("nobody_left_with_every_right",)
    file.confirm_rights("staff_b", PASS, ["approve_replies"])


def test_an_unknown_right_cannot_be_confirmed(tmp_path: Path) -> None:
    file = version_1(tmp_path / "approvers.json", "staff_a")
    wrong = ("staff_a", PASS, [*ALL_RIGHTS, "confirm:everything"])
    assert refused(file.confirm_rights, *wrong) == ("unknown_right",)
    assert file.stated() == {"staff_a": None}


# ------------------------------------------------------------------ 3: deleted rights
CONFIRM = ("confirm-rights", *BOB, "--may", "all")


def approvers_of(install: Install) -> ApproverFile:
    return ApproverFile(load_replies_config(load_config(install.path)).approver_file)


@pytest.mark.parametrize("may", [(), ("approve_replies",)])
def test_deleted_rights_are_not_confirmed_again(
    install: Install, may: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    add_bob(install, *may)
    edit(approvers_of(install), lambda data: data["staff_bob"].pop("rights"))
    terminal = Terminal(OTHER)
    assert install.reply(terminal, *CONFIRM) == 1
    assert refusal(capsys) == ["approver_had_rights_before"]
    assert "rights --approver staff_bob --by" in terminal.text
    assert approvers_of(install).stated()["staff_bob"] is None
    # the way out: somebody else gives them
    both = Terminal(PASSPHRASE, OTHER)
    assert install.reply(both, "rights", *BOB, *BY, "--may", "approve_replies") == 0
    assert approvers_of(install).unlock("staff_bob", OTHER)


def test_the_hint_does_not_suggest_every_right(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    add_bob(install)
    edit(approvers_of(install), lambda data: data["staff_bob"].pop("rights"))
    terminal = Terminal()
    assert install.reply(terminal, "approve", "--reply-id", install.prepare(), *BOB) == 1
    assert refusal(capsys) == ["approver_rights_not_confirmed"]
    assert "all" not in terminal.text.split() and "as before" not in terminal.text
    assert "ask another approver" in terminal.text


def test_who_must_confirm_first_is_told(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    version_1(approvers_of(install).path, "staff_dora")
    terminal = Terminal(PASS)
    given = ("--approver", "staff_dora", "--may", "approve_replies")
    assert install.reply(terminal, "confirm-rights", *given) == 1
    assert refusal(capsys) == ["nobody_left_with_every_right"]
    assert "At least one approver must have every right" in terminal.text
