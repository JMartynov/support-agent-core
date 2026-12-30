"""``saf-cli health`` counts approvals: totals only, never a person, never a problem."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import TENANT
from h07_testkit import ALICE, START, ReplyBench, reply_ticket, run
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core import AuthContext
from saf_core.picture_release import PictureReleaseConfig, ReleaseStore
from saf_core.picture_release.desk import ReleaseDesk, ScriptedReleaser
from saf_core.replies.approvers import ScriptedApprover
from saf_core.replies.config import ScriptedApproverSection
from saf_testkit import made_up_pictures as made_up
from test_issue102_ticket_changes import Bench as ChangeBench
from test_issue126_health import Site

STAFF = "staff_42"
REPLY, CHANGE, PICTURE = "customer_reply", "ticket_change", "picture_release"
NONE = {"replies": "too few", "ticket_changes": "too few", "pictures": "too few"}


@pytest.fixture
def site(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Site:
    return Site(tmp_path, capsys)


ACTIONS = {REPLY: "reply_approved", CHANGE: "change_approved", PICTURE: "released"}


def approved(site: Site, kind: str, *seconds: int | None, **more: Any) -> None:
    for value in seconds:
        timed = {} if value is None else {"decision_seconds": value}
        record = {"action": ACTIONS[kind], "approved_by": STAFF, "mode": "person", **timed, **more}
        site.audit.append(TENANT, kind, record)


def other(site: Site, kind: str, action: str, *reasons: str) -> None:
    site.audit.append(TENANT, kind, {"action": action, "reasons": list(reasons)})


def test_totals_of_the_replies(site: Site) -> None:
    approved(site, REPLY, 2, 3, 40, 50, 60)
    other(site, REPLY, "reply_cancelled", "rejected:wrong_answer")
    other(site, REPLY, "reply_cancelled", "cancelled_by_person")
    other(site, REPLY, "reply_cancelled", "new_message")  # nobody refused it
    other(site, REPLY, "reply_replaced", "by:reply_1")
    other(site, REPLY, "reply_refused", "contact_data")
    code, report = site.health()
    assert code == 0 and report["ok"] is True
    assert report["approvals"] == {
        **NONE,
        "replies": {
            "approved": 5,
            "refused_by_a_person": 2,
            "replaced_texts": 1,
            "refused_by_the_rules": 1,
            "seconds_to_decide": {"median": 40, "up_to_10_seconds": 2, "of": 5},
        },
    }
    assert STAFF not in json.dumps(report)


def test_fewer_than_five_show_no_number(site: Site) -> None:
    approved(site, REPLY, 1, 1, 1, 1)
    other(site, REPLY, "reply_refused", "contact_data")
    code, report = site.health()
    assert code == 0 and report["approvals"] == NONE


def test_ten_seconds_are_quick_and_eleven_are_not(site: Site) -> None:
    approved(site, REPLY, 9, 10, 11, 11, 12)
    timed = site.health()[1]["approvals"]["replies"]["seconds_to_decide"]
    assert timed == {"median": 11, "up_to_10_seconds": 2, "of": 5}


def test_quick_approvals_are_no_problem(site: Site) -> None:
    approved(site, REPLY, *[0] * 50)
    code, report = site.health()
    assert code == 0 and report["problems"] == []


def test_the_script_is_not_counted(site: Site) -> None:
    script: dict[str, Any] = {"approved_by": "scripted-test-approver"}
    approved(site, REPLY, *[1] * 9, **script, mode="scripted_test")
    approved(site, PICTURE, *[1] * 9, **script, mode="scripted_test")
    approved(site, PICTURE, *[None] * 9, **script)  # as an earlier version wrote it
    assert site.health()[1]["approvals"] == NONE


def test_changes_and_pictures(site: Site) -> None:
    approved(site, CHANGE, 5, 6, 7, 8, 9)
    approved(site, CHANGE, *[None] * 5, action="change_applying")  # the same approvals, used
    other(site, CHANGE, "change_cancelled", "cancelled_by_person")
    approved(site, PICTURE, 30, 30, 30, 30, 31)
    found = site.health()[1]["approvals"]
    timed = {"median": 7, "up_to_10_seconds": 5, "of": 5}
    assert found["ticket_changes"] == {
        "approved": 5,
        "refused_by_a_person": 1,
        "seconds_to_decide": timed,
    }
    assert found["pictures"] == {
        "approved": 5,
        "seconds_to_decide": {"median": 30, "up_to_10_seconds": 0, "of": 5},
    }


def test_approvals_without_a_time_are_counted_but_not_timed(site: Site) -> None:
    approved(site, REPLY, *[None] * 4, 3)
    replies = site.health()[1]["approvals"]["replies"]
    assert replies["approved"] == 5 and replies["seconds_to_decide"] == "too few"


def test_older_approvals_and_another_tenant_are_not_counted(site: Site) -> None:
    approved(site, REPLY, *[3] * 4)
    record = {"action": "reply_approved", "mode": "person", "decision_seconds": 1}
    for _ in range(5):
        site.audit.append("tenant_other", REPLY, record)
    row = {"tenant_id": TENANT, "decision_type": REPLY, "created_at": "2020-01-01T00:00:00+00:00"}
    row |= {"decision_json": json.dumps(record), "prev_hash": "x", "entry_hash": "y"}
    site.insert("audit_trail_decisions", row)
    assert site.health()[1]["approvals"] == NONE


# ------------------------------------------------------------------ what is stored
def of_action(records: list[dict[str, Any]], action: str) -> dict[str, Any]:
    [found] = [r for r in records if r["action"] == action]
    return found


def test_a_reply_stores_the_seconds_with_the_approval_only(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    draft = bench.prepare()
    review = run(bench.sender.review(draft.reply_id))
    bench.wait(7.9)
    bench.send(bench.sender.approve(review, ALICE).approval_id)
    records = [json.loads(row) for row in bench.audit_json()]
    assert of_action(records, "reply_approved")["decision_seconds"] == 8  # rounded up
    assert "decision_seconds" not in of_action(records, "reply_sending")


def test_a_script_stores_no_seconds(tmp_path: Path) -> None:
    section = ScriptedApproverSection(enabled=True)
    bench = ReplyBench(tmp_path, config={"scripted_approver": section})
    bench.approve(bench.prepare(), ScriptedApprover(bench.replies))
    record = of_action([json.loads(row) for row in bench.audit_json()], "reply_approved")
    assert record["mode"] == "scripted_test" and "decision_seconds" not in record


def test_a_change_stores_the_seconds(tmp_path: Path) -> None:
    b = ChangeBench(tmp_path)
    review = run(b.applier.review(b.propose()))
    b.now = b.now.replace(second=12)
    b.apply(b.applier.approve(review, ALICE).approval_id)
    records = b.records.audit.records_of("tenant_test", "t1")
    assert of_action(records, "change_approved")["decision_seconds"] == 12
    assert "decision_seconds" not in of_action(records, "change_applying")


@pytest.mark.parametrize("scripted", [False, True])
def test_a_picture_stores_the_seconds_and_who_decided(tmp_path: Path, scripted: bool) -> None:
    files = [{"attachment_id": "f1", "filename": "a.png", "mime": "image/png", "size_bytes": 0}]
    adapter = FakeReplyAdapter(
        tickets=[reply_ticket(attachments=files)], test_recipients=["contact_a"]
    )
    adapter.attachment_files = {"f1": made_up.png()}
    bench = ReplyBench(tmp_path, adapter=adapter)
    config = PictureReleaseConfig(
        enabled=True, scripted_release=scripted, approver_file=bench.replies.approver_file
    )
    auth = AuthContext(tenant_id="tenant_test", acl_scopes=("l1",))
    store = ReleaseStore(tmp_path / "pictures.db")
    desk = ReleaseDesk(adapter, auth, config, store, bench.records.audit, bench.clock)
    look = run(desk.look("t1", "f1"))
    assert look.shown_at == START
    bench.wait(20)
    desk.release(look, ScriptedReleaser() if scripted else ALICE)
    record = of_action(bench.records.audit.records_of("tenant_test", "t1"), "released")
    assert record["mode"] == ("scripted_test" if scripted else "person")
    assert record.get("decision_seconds") == (None if scripted else 20)


@pytest.mark.parametrize(("waited", "stored"), [(10.0, 10), (10.9, 11), (0.2, 1), (0, 0)])
def test_a_started_second_counts(tmp_path: Path, waited: float, stored: int) -> None:
    bench = ReplyBench(tmp_path / "replies")
    review = run(bench.sender.review(bench.prepare().reply_id))
    bench.wait(waited)
    bench.sender.approve(review, ALICE)
    assert json.loads(bench.audit_json()[-1])["decision_seconds"] == stored
    b = ChangeBench(tmp_path)
    change = run(b.applier.review(b.propose()))
    b.now += timedelta(seconds=waited)
    b.applier.approve(change, ALICE)
    record = b.records.audit.records_of("tenant_test", "t1")[-1]
    assert record["decision_seconds"] == stored
