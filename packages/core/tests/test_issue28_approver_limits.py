"""What one approver may do: replies, kinds of doubt, fields, pictures, other approvers."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, get_args

import pytest
from h07_testkit import ALICE, START, TENANT, ReplyBench, register_approvers, reply_ticket, run
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core import AuthContext
from saf_core.changes.config import ChangeField
from saf_core.picture_release import PictureReleaseConfig, ReleaseStore
from saf_core.picture_release.desk import ReleaseDesk
from saf_core.replies import approvers
from saf_core.replies.approvers import ApproverFile, PersonApprover, RightsChange
from saf_core.replies.rights import (
    ALL_RIGHTS,
    CHANGE_FIELDS,
    KNOWN_RIGHTS,
    NO_RIGHTS,
    missing,
    to_change,
    to_confirm,
    to_send,
)
from saf_testkit import made_up_pictures as made_up
from test_h07_guards import refused
from test_issue102_ticket_changes import ASSIGN, CLOSE
from test_issue102_ticket_changes import Bench as ChangeBench

PASS = "FAKE correct horse battery"  # noqa: S105 - test value
OTHER = "FAKE another passphrase"
PROMISE = "Hello,\n\nwe will refund you the full price next week.\n\nBest regards"
DOUBT = "unsupported_promise"


def person(path: Path, *may: str) -> PersonApprover:
    """``staff_carol`` has exactly these rights in this file from now on."""
    file = ApproverFile(path)
    if "staff_carol" in file.stated():
        file.change_rights("staff_carol", OTHER, may, ALICE)
    else:
        file.register("staff_carol", OTHER, ALICE, may)
    return file.unlock("staff_carol", OTHER)


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """The cost of the passphrase check has its own tests."""
    monkeypatch.setattr(approvers, "_COSTS", dict.fromkeys(approvers._COSTS, 2**4))


@pytest.fixture
def notes() -> list[RightsChange]:
    return []


@pytest.fixture
def file(tmp_path: Path, notes: list[RightsChange]) -> ApproverFile:
    """``staff_a`` has every right."""
    made = ApproverFile(tmp_path / "approvers.json", notes.append)
    made.register("staff_a", PASS)
    return made


def with_b(file: ApproverFile, *may: str) -> tuple[PersonApprover, PersonApprover]:
    alice = file.unlock("staff_a", PASS)
    file.register("staff_b", OTHER, alice, may)
    return alice, file.unlock("staff_b", OTHER)


def edit(file: ApproverFile, change: Callable[[dict[str, Any]], object]) -> None:
    data = json.loads(file.path.read_text("utf-8"))
    change(data)
    file.path.write_text(json.dumps(data), encoding="utf-8")


# ------------------------------------------------------------------ the names
def test_the_fields_are_those_of_ticket_changes() -> None:
    assert get_args(ChangeField) == CHANGE_FIELDS


def test_every_covers_one_kind_only() -> None:
    assert missing(["confirm:every"], ["confirm:x", "change:x"]) == ("change:x",)
    assert missing(["confirm:x"], ["confirm:every"]) == ("confirm:every",)
    assert missing(["every", "approve_replies:every"], ["release_pictures"]) != ()
    assert not missing(ALL_RIGHTS, KNOWN_RIGHTS)


# ------------------------------------------------------------------ replies
def test_without_the_right_no_reply_is_approved(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    draft, path = bench.prepare(), bench.replies.approver_file
    everything_else = ALL_RIGHTS - {"approve_replies"}
    for may in (NO_RIGHTS, everything_else):
        reasons = ("approver_may_not:approve_replies",)
        assert refused(bench.approve, draft, person(path, *may)) == reasons
    assert "reply_approved" not in "".join(bench.audit_json())
    carol = person(path, "approve_replies")
    assert bench.send(bench.approve(draft, carol), carol)


def test_a_kind_of_doubt_needs_its_own_right(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    draft = bench.prepare("Hello,\n\nwe will fix this by Friday.\n\nBest regards")
    review = run(bench.sender.review(draft.reply_id))
    labels = {found.label for found in review.doubts}
    assert labels
    path = bench.replies.approver_file
    lacks = person(path, "approve_replies", "confirm:says_it_is_an_ai")
    reasons = tuple(f"approver_may_not:confirm:{label}" for label in sorted(labels))
    assert refused(bench.sender.approve, review, lacks, review.questions) == reasons
    may = person(path, *to_send(labels))
    approval = bench.sender.approve(review, may, review.questions)
    # checked again before it is sent, and the approval has ended
    person(path, "approve_replies", "confirm:says_it_is_an_ai")
    assert refused(bench.send, approval.approval_id, may) == reasons
    assert refused(bench.send, approval.approval_id, may) == ("approval_already_used",)
    assert bench.sent == []


def test_a_right_that_is_taken_away_after_the_approval_counts(
    tmp_path: Path, file: ApproverFile
) -> None:
    alice, bob = with_b(file, "approve_replies")
    bench = ReplyBench(tmp_path / "bench")
    file.path.replace(bench.replies.approver_file)
    file = ApproverFile(bench.replies.approver_file)
    approval = bench.approve(bench.prepare(), bob)
    file.change_rights("staff_b", OTHER, NO_RIGHTS, alice)
    assert refused(bench.send, approval, bob) == ("approver_may_not:approve_replies",)
    approval = bench.approve(bench.prepare(), alice)
    file.register("staff_c", OTHER, alice, ALL_RIGHTS)
    file.unregister("staff_a", file.unlock("staff_c", OTHER))
    assert refused(bench.send, approval, alice) == ("approver_not_registered",)
    assert bench.sent == []


# ------------------------------------------------------------------ ticket changes
def test_a_field_needs_its_own_right(tmp_path: Path) -> None:
    b = ChangeBench(tmp_path)
    review = run(b.applier.review(b.propose(CLOSE + ASSIGN)))
    path, half = b.config.approver_file, ("change:status_ref", "approve_replies")
    reasons = ("approver_may_not:change:assigned_staff_ref",)
    assert refused(b.applier.approve, review, person(path, *half)) == reasons
    may = person(path, "change:status_ref", "change:assigned_staff_ref")
    approval = b.applier.approve(review, may).approval_id
    person(path, *half)
    assert refused(lambda: run(b.applier.apply(approval, may))) == reasons
    assert refused(lambda: run(b.applier.apply(approval, may))) == ("approval_already_used",)
    assert b.value() == "open" and b.adapter.post_calls == 0


# ------------------------------------------------------------------ pictures
def test_a_picture_needs_its_own_right(tmp_path: Path) -> None:
    files = [{"attachment_id": "f1", "filename": "a.png", "mime": "image/png", "size_bytes": 0}]
    adapter = FakeReplyAdapter(
        tickets=[reply_ticket(attachments=files)], test_recipients=["contact_a"]
    )
    adapter.attachment_files = {"f1": made_up.png()}
    store = ReleaseStore(tmp_path / "pictures.db")
    auth = AuthContext(tenant_id=TENANT, acl_scopes=("l1",))
    audit = ReplyBench(tmp_path / "bench").records.audit
    path = register_approvers(tmp_path)
    config = PictureReleaseConfig(enabled=True, approver_file=path)
    desk = ReleaseDesk(adapter, auth, config, store, audit, lambda: START)
    look = run(desk.look("t1", "f1"))
    lacks = person(path, *(ALL_RIGHTS - {"release_pictures"}))
    assert refused(desk.release, look, lacks) == ("approver_may_not:release_pictures",)
    assert store.live(TENANT, "t1", "f1", START) is None
    assert desk.release(look, person(path, "release_pictures")).approver_id == "staff_carol"


# ------------------------------------------------------------------ giving rights
def test_the_first_gets_everything_and_the_next_nothing(file: ApproverFile) -> None:
    _, bob = with_b(file)
    assert file.stated() == {"staff_a": ALL_RIGHTS, "staff_b": NO_RIGHTS}
    assert file.rights_of(bob) == NO_RIGHTS
    assert json.loads(file.path.read_text("utf-8"))["$version"] == 2


def test_the_first_cannot_be_registered_with_less(tmp_path: Path) -> None:
    """Otherwise ``may`` would be ignored without a word."""
    empty = ApproverFile(tmp_path / "empty.json")
    reasons = ("first_approver_gets_every_right",)
    assert refused(empty.register, "staff_a", PASS, None, ["approve_replies"]) == reasons
    assert empty.is_empty()
    empty.register("staff_a", PASS, None, ALL_RIGHTS)


def test_nobody_gives_what_they_do_not_have(file: ApproverFile) -> None:
    before = file.path.read_bytes()
    alice, bob = with_b(file, "register_others", "approve_replies", "confirm:claimed_action")
    assert file.path.read_bytes() != before
    third = ("staff_c", PASS, bob)
    assert refused(file.register, *third, ["release_pictures"]) == ("cannot_give:release_pictures",)
    assert refused(file.register, *third, ["confirm:every"]) == ("cannot_give:confirm:every",)
    assert refused(file.change_rights, "staff_b", OTHER, ALL_RIGHTS, bob)[0].startswith(
        "cannot_give:"
    )
    file.register(*third, ["approve_replies"])
    carol = file.unlock("staff_c", PASS)
    lacks = ("approver_may_not:register_others",)
    assert refused(file.register, "staff_d", PASS, carol) == lacks
    assert refused(file.change_rights, "staff_c", PASS, NO_RIGHTS, carol) == lacks
    assert refused(file.unregister, "staff_a", carol) == lacks
    file.change_rights("staff_c", PASS, ["release_pictures"], alice)
    assert file.rights_of(carol) == {"release_pictures"}


def test_an_unknown_right_cannot_be_given(file: ApproverFile) -> None:
    alice = file.unlock("staff_a", PASS)
    assert refused(file.register, "staff_b", OTHER, alice, ["confirm:everything"]) == (
        "unknown_right",
    )
    assert set(file.stated()) == {"staff_a"}


def test_a_voucher_must_prove_the_key(file: ApproverFile) -> None:
    false = PersonApprover("staff_a", b"x" * 32)
    assert refused(file.register, "staff_b", OTHER, false) == ("approver_rights_not_valid",)
    assert refused(file.unregister, "staff_a", false) == ("approver_rights_not_valid",)


def test_the_last_one_with_every_right_stays(file: ApproverFile) -> None:
    alice, _ = with_b(file, "approve_replies")
    reasons = ("nobody_left_with_every_right",)
    assert refused(file.unregister, "staff_a", alice) == reasons
    assert refused(file.change_rights, "staff_a", PASS, ["approve_replies"], alice) == reasons
    file.unregister("staff_b", alice)
    assert set(file.stated()) == {"staff_a"}
    assert refused(file.unlock, "staff_b", OTHER) == ("approver_not_authenticated",)


def test_every_change_is_noted_before_it_is_made(
    file: ApproverFile, notes: list[RightsChange]
) -> None:
    alice, bob = with_b(file, "approve_replies")
    file.change_rights("staff_b", OTHER, ["release_pictures"], alice)
    file.unregister("staff_b", alice)
    assert [(n.action, n.approver_id, n.by) for n in notes] == [
        ("approver_registration", "staff_a", "first_approver"),
        ("approver_registration", "staff_b", "staff_a"),
        ("approver_rights_change", "staff_b", "staff_a"),
        ("approver_removal", "staff_b", "staff_a"),
    ]
    assert (notes[2].before, notes[2].may) == (
        frozenset({"approve_replies"}),
        frozenset({"release_pictures"}),
    )

    def fails(_: RightsChange) -> None:
        raise OSError

    before = file.path.read_bytes()
    with pytest.raises(OSError):
        ApproverFile(file.path, fails).register("staff_c", OTHER, alice)
    assert file.path.read_bytes() == before


# ------------------------------------------------------------------ a change by hand
@pytest.mark.parametrize(
    "change",
    [
        lambda b: b["rights"]["may"].append("approve_replies"),
        lambda b: b["rights"]["may"].clear(),
        lambda b: b["rights"].update(by="staff_z"),
        lambda b: b["rights"].update(at="2020-01-01T00:00:00+00:00"),
        lambda b: b["rights"].update(mac="0" * 64),
        lambda b: b["rights"].update(more="x"),
        lambda b: b.update(registered_by="first_approver"),
    ],
)
def test_a_change_by_hand_is_noticed(
    file: ApproverFile, change: Callable[[dict[str, Any]], object]
) -> None:
    alice, bob = with_b(file, "release_pictures")
    edit(file, lambda data: change(data["staff_b"]))
    assert refused(file.unlock, "staff_b", OTHER) == ("approver_rights_not_valid",)
    assert refused(file.require, bob, ["release_pictures"]) == ("approver_rights_not_valid",)
    assert file.rights_of(file.unlock("staff_a", PASS)) == ALL_RIGHTS  # the others still work
    file.unregister("staff_b", alice)  # the way out
    file.register("staff_b", OTHER, alice)


def test_the_rights_of_somebody_else_do_not_fit(file: ApproverFile) -> None:
    with_b(file)
    edit(file, lambda data: data["staff_b"].update(rights=data["staff_a"]["rights"]))
    assert refused(file.unlock, "staff_b", OTHER) == ("approver_rights_not_valid",)


@pytest.mark.parametrize("rights", [[], {}, {"may": "approve_replies"}, None, {"may": [1]}])
def test_damaged_rights_refuse_the_file(file: ApproverFile, rights: object) -> None:
    edit(file, lambda data: data["staff_a"].update(rights=rights))
    assert refused(file.unlock, "staff_a", PASS) == ("approver_file_unreadable",)


def test_known_gap_a_person_can_sign_their_own_rights(file: ApproverFile) -> None:
    """Whoever writes the file and knows their own passphrase is not stopped: the documents say so.
    If this fails, the protection became better: change ADR-013, section 10."""
    _, bob = with_b(file)

    def forge(data: dict[str, Any]) -> None:
        entry = data["staff_b"]
        entry["rights"]["may"] = sorted(ALL_RIGHTS)
        data["staff_b"] = approvers._sealed("staff_b", entry, bob.sign)

    edit(file, forge)
    assert file.rights_of(file.unlock("staff_b", OTHER)) == ALL_RIGHTS


# ------------------------------------------------------------------ files of version 1
def version_1(path: Path, *names: str) -> ApproverFile:
    salt = bytes(range(16))
    entry = {
        "salt": salt.hex(),
        "check": approvers._derive(PASS, salt, "n=131072,r=8,p=1")[1],
        "scrypt": "n=131072,r=8,p=1",
        "registered_at": "2026-01-01T00:00:00+00:00",
        "registered_by": "first_approver",
    }
    path.write_text(json.dumps(dict.fromkeys(names, entry)), encoding="utf-8")
    return ApproverFile(path)


def test_an_entry_of_version_1_allows_nothing_until_it_is_confirmed(tmp_path: Path) -> None:
    file = version_1(tmp_path / "approvers.json", "staff_a", "staff_b")
    before = file.path.read_bytes()
    assert file.stated() == {"staff_a": None, "staff_b": None}
    assert refused(file.unlock, "staff_a", PASS) == ("approver_rights_not_confirmed",)
    assert refused(file.unlock, "staff_a", OTHER) == ("approver_not_authenticated",)
    assert refused(file.confirm_rights, "staff_a", OTHER, ALL_RIGHTS) == (
        "approver_not_authenticated",
    )
    assert refused(file.confirm_rights, "staff_a", PASS, []) == ("rights_not_named",)
    assert file.path.read_bytes() == before  # nothing by itself
    file.confirm_rights("staff_a", PASS, ALL_RIGHTS)
    assert file.rights_of(file.unlock("staff_a", PASS)) == ALL_RIGHTS
    assert refused(file.unlock, "staff_b", PASS) == ("approver_rights_not_confirmed",)
    assert refused(file.confirm_rights, "staff_a", PASS, ALL_RIGHTS) == (
        "rights_already_confirmed",
    )
    file.confirm_rights("staff_b", PASS, ["approve_replies"])
    assert file.stated()["staff_b"] == frozenset({"approve_replies"})


def test_rights_written_into_a_file_of_version_1_have_no_effect(tmp_path: Path) -> None:
    file = version_1(tmp_path / "approvers.json", "staff_a")
    edit(file, lambda data: data["staff_a"].update(rights={"may": sorted(ALL_RIGHTS)}))
    assert file.stated() == {"staff_a": None}
    assert refused(file.unlock, "staff_a", PASS) == ("approver_rights_not_confirmed",)


def test_an_older_program_refuses_the_new_file(
    file: ApproverFile, monkeypatch: pytest.MonkeyPatch
) -> None:
    alice = file.unlock("staff_a", PASS)
    before = file.path.read_bytes()
    monkeypatch.setattr(approvers, "FILE_VERSION", 1)
    reasons = ("approver_file_from_newer_version",)
    assert refused(file.unlock, "staff_a", PASS) == reasons
    assert refused(file.register, "staff_b", OTHER, alice) == reasons
    assert file.path.read_bytes() == before


def test_to_confirm_and_to_change_name_what_is_known() -> None:
    assert to_confirm(["claimed_action"]) | to_change(["status_ref"]) <= KNOWN_RIGHTS
