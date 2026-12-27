"""Owner decision of 2026-12-23, "simulator only" (ADR-013 section 9): the scripted approver may
confirm doubtful wording while the adapter is proven to talk to its emulator. Nowhere else."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, TENANT, TEXT, ReplyBench, reply_ticket, run
from pydantic import ValidationError
from saf_adapter_sdk import IN_PROCESS, ConnectionFacts
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.replies import ReplyRefused, ReplyState, ReplyStore
from saf_core.replies import cli as reply_cli
from saf_core.replies.approvers import ScriptedApprover, is_local_emulator
from saf_core.replies.config import ScriptedApproverSection
from test_h07_cli import Install, Terminal
from test_issue73_doubts import PROMISE, refused, review

ONLY_A_PERSON = ("doubtful_wording_needs_a_person",)
ON = {"enabled": True, "confirm_doubtful_on_emulator": True}
#: What an adapter may report; only the first group is proof.
LOCAL = [
    ConnectionFacts(emulator=True, address=IN_PROCESS),
    ConnectionFacts(emulator=True, address="127.0.0.1"),
    ConnectionFacts(emulator=True, address="127.8.0.1"),
    ConnectionFacts(emulator=True, address="::1"),
]
NOT_LOCAL = {
    "unknown": None,
    "nothing reported": ConnectionFacts(),
    "helpdesk": ConnectionFacts(emulator=False, address="203.0.113.7"),
    "local, but not the emulator": ConnectionFacts(emulator=False, address="127.0.0.1"),
    "in process, but not the emulator": ConnectionFacts(emulator=False, address=IN_PROCESS),
    "emulator elsewhere": ConnectionFacts(emulator=True, address="203.0.113.7"),
    "emulator in the local network": ConnectionFacts(emulator=True, address="192.168.0.10"),
    "all interfaces": ConnectionFacts(emulator=True, address="0.0.0.0"),  # noqa: S104
    "no address": ConnectionFacts(emulator=True),
    "a name": ConnectionFacts(emulator=True, address="localhost"),
    "a misleading name": ConnectionFacts(emulator=True, address="127.0.0.1.example.test"),
    "address with a port": ConnectionFacts(emulator=True, address="127.0.0.1:8080"),
    "an address written as a number": ConnectionFacts(emulator=True, address="2130706433"),
    "nearly the word": ConnectionFacts(emulator=True, address="In-Process"),
}


def bench_with(tmp_path: Path, **scripted: Any) -> tuple[ReplyBench, ScriptedApprover]:
    section = ScriptedApproverSection(**{**ON, **scripted})
    bench = ReplyBench(tmp_path / "a", config={"scripted_approver": section})
    return bench, ScriptedApprover(bench.replies)


def approve(bench: ReplyBench, scripted: ScriptedApprover, text: str = PROMISE) -> str:
    shown = review(bench, bench.prepare(text))
    return bench.sender.approve(shown, scripted, shown.questions).approval_id


# ------------------------------------------------------------------ what counts as the emulator


@pytest.mark.parametrize("facts", LOCAL, ids=lambda f: f.address)
def test_a_local_emulator_is_proven(facts: ConnectionFacts) -> None:
    assert is_local_emulator(facts)


@pytest.mark.parametrize("facts", NOT_LOCAL.values(), ids=NOT_LOCAL)
def test_everything_else_is_not_the_emulator(facts: ConnectionFacts | None) -> None:
    assert not is_local_emulator(facts)


# ------------------------------------------------------------------ allowed on the emulator


@pytest.mark.parametrize("facts", LOCAL, ids=lambda f: f.address)
def test_the_script_confirms_on_the_emulator(tmp_path: Path, facts: ConnectionFacts) -> None:
    bench, scripted = bench_with(tmp_path)
    bench.adapter.connection = facts
    assert bench.send(approve(bench, scripted), scripted).state == ReplyState.SENT
    assert bench.sent == [PROMISE]


def test_the_records_say_that_a_script_confirmed(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    approval_id = approve(bench, scripted)
    approval = bench.store.approval(TENANT, approval_id)
    assert approval is not None and approval.confirmed_by == "test_script"
    bench.send(approval_id, scripted)
    rows = [json.loads(r) for r in bench.audit_json()]
    for action in ("reply_approved", "reply_sending"):
        [row] = [r for r in rows if action in json.dumps(r)]
        text = json.dumps(row)
        assert "confirmed_by_test_script:1" in text and "doubtful:unsupported_promise" in text
        assert '"confirmed:1"' not in text and "scripted_test" in text
    assert "guarantee" not in "".join(bench.audit_json())


def test_a_person_is_recorded_as_a_person(tmp_path: Path) -> None:
    bench, _ = bench_with(tmp_path)
    shown = review(bench, bench.prepare(PROMISE))
    approval = bench.sender.approve(shown, ALICE, shown.questions)
    assert approval.confirmed_by == "person"
    assert "test_script" not in "".join(bench.audit_json())
    clean = bench.approve(bench.prepare(TEXT))
    stored = bench.store.approval(TENANT, clean)
    assert stored is not None and stored.confirmed_by is None


# ------------------------------------------------------------------ refused everywhere else


def test_off_by_default_and_never_by_a_look_alike_value(tmp_path: Path) -> None:
    assert ScriptedApproverSection(enabled=True).confirm_doubtful_on_emulator is False
    for value in ("true", "yes", 1, "on"):
        with pytest.raises(ValidationError):
            ScriptedApproverSection.model_validate({"confirm_doubtful_on_emulator": value})
    bench, scripted = bench_with(tmp_path, confirm_doubtful_on_emulator=False)
    assert refused(approve, bench, scripted) == ONLY_A_PERSON
    off = ScriptedApproverSection(enabled=False, confirm_doubtful_on_emulator=True)
    config = bench.replies.model_copy(update={"scripted_approver": off})
    assert refused(ScriptedApprover, config) == ("scripted_approver_off",)


@pytest.mark.parametrize("facts", NOT_LOCAL.values(), ids=NOT_LOCAL)
def test_refused_when_approving(tmp_path: Path, facts: ConnectionFacts | None) -> None:
    """The setting is on and the adapter still calls the target a test target, as the test account
    of a real helpdesk or a manipulated configuration would."""
    bench, scripted = bench_with(tmp_path)
    bench.adapter.connection = facts
    assert refused(approve, bench, scripted) == ONLY_A_PERSON
    assert bench.sent == [] and bench.adapter.reply_posts == 0
    # Wording without a mark may still go to a test target, as before.
    assert bench.send(approve(bench, scripted, TEXT), scripted).state == ReplyState.SENT


@pytest.mark.parametrize("facts", NOT_LOCAL.values(), ids=NOT_LOCAL)
def test_refused_when_the_target_changed_before_sending(
    tmp_path: Path, facts: ConnectionFacts | None
) -> None:
    bench, scripted = bench_with(tmp_path)
    approval_id = approve(bench, scripted)
    bench.adapter.connection = facts
    assert refused(bench.send, approval_id, scripted) == ONLY_A_PERSON
    bench.adapter.connection = LOCAL[0]  # one failure ends the approval
    assert refused(bench.send, approval_id, scripted) == ("approval_already_used",)
    assert bench.sent == [] and bench.adapter.reply_posts == 0


def test_refused_for_a_recipient_that_is_not_on_the_test_list(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    bench.adapter.test_recipients = set()
    assert refused(approve, bench, scripted) == ("not_a_test_target",)
    context = run(bench.adapter.get_reply_context("t1"))
    assert is_local_emulator(context.connection) and not scripted.may_confirm(context)


def test_every_question_must_still_be_answered(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    shown = review(bench, bench.prepare(PROMISE))
    assert refused(bench.sender.approve, shown, scripted) == ("doubt_not_confirmed",)


def test_an_approval_of_a_person_does_not_become_the_scripts(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    shown = review(bench, bench.prepare(PROMISE))
    person = bench.sender.approve(shown, ALICE, shown.questions)
    forged = dataclasses.replace(person, approval_id="forged", approver_id=scripted.approver_id)
    bench.store.add_approval(forged)
    assert refused(bench.send, "forged", scripted) == ("approval_not_valid",)


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("The password is Winter2026.", "contains_credential"),
        ("Please run: sudo rm -rf /opt/acme", "command"),
        ("\n".join(f"We guarantee that part {n} works." for n in range(4)), "too_many_doubts"),
    ],
)
def test_certain_findings_and_the_limits_stay(tmp_path: Path, text: str, reason: str) -> None:
    bench, _ = bench_with(tmp_path)
    result = bench.propose(text)
    assert result.draft is None and reason in result.problems


# ------------------------------------------------------------------ the command


def _installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, facts: ConnectionFacts | None, **scripted: Any
) -> tuple[Install, FakeReplyAdapter]:
    adapter = FakeReplyAdapter(tickets=[reply_ticket()], test_recipients=["contact_a"])
    adapter.connection = facts
    monkeypatch.setattr(reply_cli, "load_configured_adapter", lambda _config: adapter)
    return Install(tmp_path, adapter, scripted_approver={**ON, **scripted}), adapter


def test_the_command_confirms_on_the_emulator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install, adapter = _installed(tmp_path, monkeypatch, LOCAL[0])
    terminal = Terminal()
    assert install.reply(terminal, "test-approve", "--reply-id", install.prepare(PROMISE)) == 0
    stages = json.loads(terminal.text)["stages"]
    assert stages["doubts_confirmed_by"] == "test_script"
    assert stages["approved_by"] == "scripted-test-approver"
    assert adapter.replies("t1") == [PROMISE]


@pytest.mark.parametrize(
    ("facts", "setting"), [(NOT_LOCAL["helpdesk"], True), (None, True), (LOCAL[0], False)]
)
def test_the_command_refuses_otherwise(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    facts: ConnectionFacts | None,
    setting: bool,
) -> None:
    install, adapter = _installed(
        tmp_path, monkeypatch, facts, confirm_doubtful_on_emulator=setting
    )
    assert install.reply(Terminal(), "test-approve", "--reply-id", install.prepare(PROMISE)) == 1
    assert ONLY_A_PERSON[0] in capsys.readouterr().err and adapter.replies("t1") == []


# ------------------------------------------------------------------ which approval was used


def _stages(bench: ReplyBench, reply_id: str) -> dict[str, Any]:
    return reply_cli._stages(bench.records.draft(reply_id), bench.records)


def _person_approves(bench: ReplyBench, reply_id: str) -> str:
    shown = run(bench.sender.review(reply_id))
    return bench.sender.approve(shown, ALICE, shown.questions).approval_id


def test_status_names_the_approval_that_was_sent_not_the_newest(tmp_path: Path) -> None:
    """The script approves, a person approves too, then the script's approval is sent."""
    bench, scripted = bench_with(tmp_path)
    by_script = approve(bench, scripted)
    [draft] = bench.records.drafts("t1")
    bench.wait(5)
    _person_approves(bench, draft.reply_id)
    assert bench.send(by_script, scripted).state == ReplyState.SENT
    stages = _stages(bench, draft.reply_id)
    assert stages["doubts_confirmed_by"] == "test_script"
    assert stages["approved_by"] == scripted.approver_id


def test_status_names_the_person_when_theirs_was_sent(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    draft = bench.prepare(PROMISE)
    by_person = _person_approves(bench, draft.reply_id)
    bench.wait(5)
    shown = run(bench.sender.review(draft.reply_id))
    bench.sender.approve(shown, scripted, shown.questions)
    assert bench.send(by_person).state == ReplyState.SENT
    stages = _stages(bench, draft.reply_id)
    assert (stages["doubts_confirmed_by"], stages["approved_by"]) == ("person", "staff_alice")


def test_status_after_a_second_attempt_names_the_second_approval(tmp_path: Path) -> None:
    """The first use did not send anything (rate limit), so the reply was approved again."""
    section = {"scripted_approver": ScriptedApproverSection(**ON)}
    bench = ReplyBench(tmp_path / "a", faults=("reply_rate_limit",), config=section)
    scripted = ScriptedApprover(bench.replies)
    draft = bench.prepare(PROMISE)
    first = _person_approves(bench, draft.reply_id)
    with pytest.raises(ReplyRefused):
        bench.send(first)
    bench.wait(5)
    shown = run(bench.sender.review(draft.reply_id))
    second = bench.sender.approve(shown, scripted, shown.questions).approval_id
    assert _stages(bench, draft.reply_id)["doubts_confirmed_by"] == "test_script"
    assert bench.send(second, scripted).state == ReplyState.SENT
    assert _stages(bench, draft.reply_id)["doubts_confirmed_by"] == "test_script"


def test_a_store_from_before_still_answers(tmp_path: Path) -> None:
    bench, scripted = bench_with(tmp_path)
    draft = bench.send(approve(bench, scripted), scripted)
    bench.sql("ALTER TABLE reply_drafts DROP COLUMN approval_id")
    bench.records.store = ReplyStore(bench.replies.database)
    assert _stages(bench, draft.reply_id)["approved_by"] == scripted.approver_id
