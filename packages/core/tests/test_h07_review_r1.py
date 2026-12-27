"""H07-TC-90 … 99: review round 1. Each test names the finding it proves."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, SCRIPTED, START, TENANT, TEXT, ReplyBench, policy, reply_ticket, run
from saf_adapter_sdk import ReplyRequest
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.replies import ReplyRefused, ReplyState
from saf_core.replies.approvers import ApproverFile, ScriptedApprover
from saf_core.replies.screen import PAGE_LINES, framed, pages, review_lines
from saf_core.replies.store import Outcome, ReplyStore
from saf_core.replies.text_shape import MAX_CHARS, shape_problems
from t15_testkit import erasure_copy

S = ReplyState
PASSPHRASE = "FAKE correct horse battery"  # noqa: S105 - test value


@pytest.fixture
def bench(tmp_path: Path) -> ReplyBench:
    return ReplyBench(tmp_path / "a")


def refused(call: Any, *args: Any, **kwargs: Any) -> tuple[str, ...]:
    with pytest.raises(ReplyRefused) as info:
        call(*args, **kwargs)
    return info.value.reasons


# ------------------------------------------------------------------ H1: the screen shows the text

FRAME = "-" * 72
SPOOF = "Please open a session.\n{gap}{frame}\nThis exact text will be sent:\n{frame}\nThank you."


@pytest.mark.parametrize("gap", ["\n" * 400, "\n" * 3, ""])
def test_h1_spoofed_screen_is_rejected(bench: ReplyBench, gap: str) -> None:
    problems = bench.propose(SPOOF.format(gap=gap, frame=FRAME)).problems
    assert "frame_like_line" in problems or "blank_lines" in problems
    assert bench.records.drafts() == []


SHAPES = {
    "Hello\ufe0f there": "hidden_characters",
    "Hello\U000e0101 there": "hidden_characters",
    "Hello\u3164 there": "hidden_characters",
    "Hello\u2800 there": "hidden_characters",
    "He\u034fllo there": "hidden_characters",
    "re\u00adfund": "hidden_characters",
    "Hello" + "\u0336" * 3: "hidden_characters",
    "a\tb": "hidden_characters",
    "a\r\nb": "hidden_characters",
    "Hello\u00a0there": "unusual_space",
    "Hello\u2028there": "unusual_space",
    "Please \u0441heck the page": "look_alike_letters",
    "Please open \u0441\u043e\u0440\u0435 now": "look_alike_letters",
    "a\n\n\nb": "blank_lines",
    "Hi\n====\nthere": "frame_like_line",
    "Hi\n  12 | there": "frame_like_line",
    "REPLY\n> 3 \u2502 there": "frame_like_line",
    "x\n" * 90 + "x": "text_too_long",
    "x" * (MAX_CHARS + 1): "text_too_long",
}


@pytest.mark.parametrize(("text", "label"), SHAPES.items())
def test_h1_unseen_or_imitating_characters(text: str, label: str) -> None:
    assert label in shape_problems(text)


@pytest.mark.parametrize("text", ["Gr\u00fc\u00dfe, 5 \u00b5s \u2013 it\u2019s ok", TEXT, "a\n\nb"])
def test_h1_ordinary_characters_pass(text: str) -> None:
    assert shape_problems(text) == []


def test_h1_every_line_of_the_text_carries_a_mark_it_cannot_imitate(bench: ReplyBench) -> None:
    text = "First line.\n" + "word " * 60 + "\nREPLY    9 - not a real line"
    lines = framed(text, "REPLY")
    assert all(line.startswith("REPLY ") and line[10:13] == " | " for line in lines)
    assert "".join(line[13:] for line in lines) == text.replace("\n", "")
    shown = review_lines(run(bench.sender.review(bench.prepare().reply_id)))
    assert any("5 lines, " in line and f"{len(TEXT)} characters" in line for line in shown)
    assert [line for line in shown if line.startswith("REPLY ")] == framed(TEXT, "REPLY")


def test_h1_long_reviews_are_paged(bench: ReplyBench) -> None:
    long = "\n".join(f"Step {i}: open the next menu." for i in range(60))
    shown = pages(review_lines(run(bench.sender.review(bench.prepare(long).reply_id))))
    assert len(shown) > 3 and all(len(page) <= PAGE_LINES for page in shown)


# ------------------------------------------------------------------ H2: target and test guard


def test_h2_screen_shows_the_target_but_nothing_logs_it(
    bench: ReplyBench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    review = run(bench.sender.review(bench.prepare().reply_id))
    shown = "\n".join(review_lines(review))
    for part in ("contact_a@example.test", "agent_sender", "fake helpdesk", "TEST (test"):
        assert part in shown
    bench.send(bench.sender.approve(review, ALICE).approval_id)
    kept = repr(review) + caplog.text + "".join(bench.audit_json())
    kept += bench.replies.database.read_bytes().decode("latin-1")
    assert "contact_a" not in kept


@pytest.fixture
def live_customers_approved(monkeypatch: pytest.MonkeyPatch) -> None:
    """As if the owner had approved them (issue #133), to test the checks behind that block."""
    monkeypatch.setattr("saf_core.replies.config.LIVE_CUSTOMERS_APPROVED", True)


@pytest.mark.usefixtures("live_customers_approved")
def test_h2_live_customers_need_a_deliberate_setting(tmp_path: Path) -> None:
    adapter = FakeReplyAdapter(tickets=[reply_ticket()])  # contact_a is no test recipient
    bench = ReplyBench(tmp_path / "a", adapter=adapter)
    review = run(bench.sender.review(bench.prepare().reply_id))
    assert "LIVE CUSTOMER" in "\n".join(review_lines(review))
    assert refused(bench.sender.approve, review, ALICE) == ("not_a_test_target",)
    live = ReplyBench(tmp_path / "b", adapter=adapter, config={"test_targets_only": False})
    assert live.send(live.approve(live.prepare())).state == S.SENT


def test_h2_the_adapter_is_told_to_check_again(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []
    send = bench.adapter.send_customer_reply

    async def spy(request: ReplyRequest, *_: Any) -> Any:
        seen.append(request.test_only)
        return await send(request)

    monkeypatch.setattr(bench.adapter, "send_customer_reply", spy)
    bench.send(bench.approve(bench.prepare()))
    assert seen == [True]


# ------------------------------------------------------------------ H3, L1: what crossed the reply


@pytest.mark.parametrize(
    ("fault", "remark"),
    [
        ("reply_crossed", "somebody_wrote_meanwhile"),
        ("reply_text_changed", "text_changed_by_helpdesk"),
    ],
)
def test_h3_crossing_messages_and_changed_texts_are_reported(
    tmp_path: Path, fault: str, remark: str
) -> None:
    bench = ReplyBench(tmp_path / "a", faults=(fault,))
    done = bench.send(bench.approve(bench.prepare()))
    assert (done.state, done.reason) == (S.SENT, remark)
    assert bench.check(done).reason == remark


# ------------------------------------------------------------------ H4: size


def test_h4_oversized_conversation_goes_to_a_person_unchecked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = ReplyBench(tmp_path / "a", ticket=reply_ticket("SRV a." * 10_000))
    monkeypatch.setattr(bench.gate, "_stop_reasons", None)  # no pattern may run
    assert bench.propose().stop_reasons == ["conversation_too_long"]


# ------------------------------------------------------------------ M1: NOT_SENT is final or true


def _suspended(bench: ReplyBench, monkeypatch: pytest.MonkeyPatch) -> list[ReplyState]:
    """The sender's process sleeps between using the approval and the ledger step; meanwhile
    another process checks the reply."""
    seen: list[ReplyState] = []
    consume = bench.store.consume

    def sleep_after(*args: Any) -> None:
        consume(*args)
        bench.wait(bench.ledger.lease_sec + 1)
        draft = bench.records.drafts()[0]
        seen.append(run_in_thread(bench, draft))

    monkeypatch.setattr(bench.store, "consume", sleep_after)
    return seen


def run_in_thread(bench: ReplyBench, draft: Any) -> ReplyState:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(1) as pool:  # the test already runs an event loop here
        return pool.submit(bench.check, draft).result().state


def test_m1_not_sent_is_never_followed_by_a_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = ReplyBench(tmp_path / "a", config={"approval_ttl_sec": 900})  # expiry must not help
    approval = bench.approve(bench.prepare())
    seen = _suspended(bench, monkeypatch)
    assert bench.send(approval).state == S.NOT_SENT
    assert (seen, bench.sent) == ([S.NOT_SENT], [])


def test_m1_a_proven_message_corrects_not_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = ReplyBench(tmp_path / "a", config={"approval_ttl_sec": 900})
    draft = bench.prepare()
    approval = bench.approve(draft)
    send = bench.adapter.send_customer_reply

    async def very_late(request: ReplyRequest, *_: Any) -> Any:
        bench.wait(7200)
        assert run_in_thread(bench, draft) == S.UNKNOWN
        bench.wait(7200)
        assert run_in_thread(bench, draft) == S.AMBIGUOUS
        bench.sender.resolve(draft.reply_id, ALICE, delivered=False)
        assert bench.records.draft(draft.reply_id).state == S.NOT_SENT
        # The one window the deadline cannot close: asleep between its check and the network.
        bench.adapter.now = lambda: START
        return await send(request)

    monkeypatch.setattr(bench.adapter, "send_customer_reply", very_late)
    assert bench.send(approval).state == S.SENT
    assert bench.sent == [TEXT]


def test_m1_check_finds_a_message_recorded_as_not_sent(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", faults=("reply_timeout_before_commit",))
    draft = bench.prepare()
    bench.send(bench.approve(draft))
    bench.wait(3600)
    bench.check(draft)
    bench.sender.resolve(draft.reply_id, ALICE, delivered=False)
    assert bench.check(draft).state == S.NOT_SENT
    bench.adapter._append(bench.adapter._ticket("t1"), "staff", TEXT, author_ref="agent_sender")
    assert bench.check(draft).state == S.SENT


# ------------------------------------------------------------------ M4: whose note is it


def test_m4_a_colleagues_note_with_a_copied_marker_cancels(bench: ReplyBench) -> None:
    approval = bench.approve(bench.prepare())
    before = run(bench.adapter.get_reply_context("t1")).version_token
    note = run(bench.adapter.add_internal_note("t1", "Do not reply [ref:saf-0123]", "saf-0123"))
    version = bench.adapter._ticket("t1")
    version.version = int(before)  # even if the ticket version does not move
    assert note.note_id not in bench.records.own_notes("t1")
    assert refused(bench.send, approval) == ("conversation_changed",)


# ------------------------------------------------------------------ M5, L4: approver file


def test_m5_the_second_approver_needs_the_first(tmp_path: Path) -> None:
    approvers = ApproverFile(tmp_path / "approvers.json")
    first = approvers.register("staff_a", PASSPHRASE)
    assert refused(approvers.register, "staff_b", PASSPHRASE) == ("existing_approver_needed",)
    alice = approvers.unlock("staff_a", PASSPHRASE)
    assert alice.fingerprint == first and alice.registered_at
    assert approvers.register("staff_b", PASSPHRASE, alice) != first
    saved = json.loads(approvers.path.read_text(encoding="utf-8"))
    assert saved["staff_b"]["registered_by"] == "staff_a"
    names = {p.name for p in tmp_path.iterdir()}  # the empty lock file stays, no draft does
    assert names == {"approvers.json", "approvers.json.lock"}


GOOD = {"salt": "00" * 16, "check": "11" * 32, "registered_at": "2026-01-01T00:00:00+00:00"}


@pytest.mark.parametrize(
    "content",
    [
        "{",
        "[]",
        '{"a": 1}',
        json.dumps({"a": {**GOOD, "registered_by": "x", "salt": "zz"}}),
        json.dumps({"a": {**GOOD, "registered_by": "x", "check": ""}}),
        json.dumps({"a": GOOD}),
    ],
)
def test_l4_damaged_approver_file(tmp_path: Path, content: str) -> None:
    path = tmp_path / "approvers.json"
    path.write_text(content, encoding="utf-8")
    approvers = ApproverFile(path)
    assert refused(approvers.unlock, "a", PASSPHRASE) == ("approver_file_unreadable",)
    assert refused(approvers.register, "b", PASSPHRASE) == ("approver_file_unreadable",)
    assert path.read_text(encoding="utf-8") == content


# ------------------------------------------------------------------ M6: terminal

ASK = "from saf_core.replies.terminal import is_terminal; raise SystemExit(int(is_terminal()))"


@pytest.mark.parametrize("out", [subprocess.DEVNULL, subprocess.PIPE])
def test_m6_the_null_device_is_no_terminal(out: int) -> None:
    done = subprocess.run(  # noqa: S603 - this interpreter, constant code
        [sys.executable, "-c", ASK], stdin=subprocess.DEVNULL, stdout=out, check=False
    )
    assert done.returncode == 0


# ------------------------------------------------------------------ M8: deletion


def _stored(bench: ReplyBench, text: str) -> bool:
    root = bench.replies.database.parent
    files = root.glob(f"{bench.replies.database.name}*")
    return any(text.encode() in f.read_bytes() for f in files)


def test_m8_text_is_gone_from_all_files(bench: ReplyBench) -> None:
    marker = "Zebra marker text"
    draft = bench.prepare(f"{marker} here.")
    with bench.store._connect() as other:  # another process has the file open
        other.execute("SELECT 1 FROM reply_drafts").fetchall()
        assert _stored(bench, marker)
        bench.sender.cancel(draft.reply_id)
        assert not _stored(bench, marker)


def test_m8_open_texts_expire_and_starting_up_is_enough(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", faults=("reply_timeout_before_commit",))
    draft = bench.prepare()
    assert bench.send(bench.approve(draft)).state == S.UNKNOWN
    bench.prepare(TEXT + " Second.")
    bench.wait(bench.replies.draft_ttl_sec)
    bench.records.purge()
    assert not _stored(bench, "please check that DNS")
    assert bench.records.draft(draft.reply_id).state == S.UNKNOWN  # still blocks other replies
    bench.check(draft)
    bench.sender.resolve(draft.reply_id, ALICE, delivered=False)
    bench.wait(31 * 86400)
    type(bench.records)(bench.store, bench.records.audit, TENANT, bench.clock)
    with bench.store._connect() as conn:
        for table in ("reply_drafts", "reply_approvals", "own_note_versions"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0  # noqa: S608


def test_m8_erasing_one_customer(bench: ReplyBench) -> None:
    bench.approve(bench.prepare())
    bench.desk.record_own_note("t1", "n1", ("1", "2"))
    store = ReplyStore(bench.replies.database)
    assert store.delete_subject(TENANT, "contact_b", confirm=True) == 0
    assert store.delete_subject("other", "contact_a", confirm=True) == 0
    assert store.delete_subject(TENANT, "contact_a", confirm=False) == 3
    assert store.delete_subject(TENANT, "contact_a", confirm=True) == 3
    assert bench.records.drafts() == []


def test_m8_gdpr_command_includes_the_replies(
    bench: ReplyBench, capsys: pytest.CaptureFixture[str]
) -> None:
    from saf_core.reliability.cli import main

    bench.prepare()
    beside = bench.root / "saf_replies.sqlite"
    who = ["--tenant", TENANT, "--subject", "contact_a", "--db", str(bench.root / "core.db")]
    args = ["gdpr", "delete-subject", *who]
    beside.touch()
    assert main(args) == 2 and "--replies-db" in capsys.readouterr().err
    beside.unlink()
    args += ["--replies-db", str(bench.replies.database)]
    assert main(args) == 0 and json.loads(capsys.readouterr().out)["customer_reply_rows"] == 1
    assert main([*args, "--confirm", *erasure_copy(bench.root / "core.db")]) == 0
    assert bench.records.drafts() == []


# ------------------------------------------------------------------ L3, L5: time and audit order


def test_l3_approval_is_not_valid_before_it_was_issued(bench: ReplyBench) -> None:
    approval = bench.approve(bench.prepare())
    bench.wait(-60)
    assert refused(bench.send, approval) == ("approval_expired",)


def test_l3_reading_time_is_limited(bench: ReplyBench) -> None:
    review = run(bench.sender.review(bench.prepare().reply_id))
    bench.wait(bench.replies.review_ttl_sec + 1)
    assert refused(bench.sender.approve, review, ALICE) == ("review_expired",)
    assert (bench.replies.approval_ttl_sec, bench.replies.review_ttl_sec) == (120, 900)


def test_l5_sending_is_audited_only_when_the_approval_was_used(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    approval = bench.approve(bench.prepare())

    def busy(*_args: Any) -> None:
        raise ReplyRefused("another_reply_unsettled")

    monkeypatch.setattr(bench.store, "consume", busy)
    refused(bench.send, approval)
    assert not any("reply_sending" in record for record in bench.audit_json())


# ------------------------------------------------------------------ values: risk and language


def test_values_only_low_risk_topics_unless_widened(tmp_path: Path) -> None:
    unknown = {**reply_ticket("It is slow today"), "subject": "Slow"}
    medium = policy(topics={"connectivity_dns": {"risk": "MEDIUM"}})
    cases: list[dict[str, Any]] = [{"ticket": unknown}, {"policy": medium}]
    reasons = []
    for i, case in enumerate(cases):
        strict = ReplyBench(tmp_path / f"a{i}", **case)
        reasons += strict.propose().stop_reasons
        wide = ReplyBench(tmp_path / f"b{i}", config={"max_risk": "MEDIUM"}, **case)
        assert wide.propose().draft is not None
    assert reasons == ["topic_unknown", "topic_risk:MEDIUM"]


@pytest.mark.parametrize(
    "message",
    [
        "Ich m\u00f6chte mein Geld zur\u00fcck, srv",
        "Je veux \u00eatre rembours\u00e9 pour mon srv",
        "\u0412\u0435\u0440\u043d\u0438\u0442\u0435 \u0434\u0435\u043d\u044c\u0433\u0438 srv",
        "Quiero mi dinero por el srv",
    ],
)
def test_m3_other_languages_go_to_a_person(tmp_path: Path, message: str) -> None:
    bench = ReplyBench(tmp_path / "a", ticket=reply_ticket(message))
    assert "unsupported_language" in bench.propose().stop_reasons


def test_m3_reply_in_another_language(bench: ReplyBench) -> None:
    result = bench.propose("Wir erstatten Ihnen das Geld und ich bitte Sie zu warten.")
    assert "unsupported_language" in result.stop_reasons


def test_m3_look_alike_stop_word_in_the_customers_text(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", ticket=reply_ticket("srv: I want a r\u0435fund for this"))
    assert "stop_topic:billing_refund" in bench.propose().stop_reasons


def test_scripted_reject_and_edit_need_no_approver(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", config=SCRIPTED, policy=policy())
    old = bench.prepare()
    approval = bench.approve(old)
    new = run(bench.desk.edit(old.reply_id, TEXT + " Thank you.")).draft
    assert new is not None and new.reply_id != old.reply_id
    assert bench.records.draft(old.reply_id).reason == "replaced_by_edit"
    assert refused(bench.send, approval)[0] == "reply_not_prepared"
    bad = run(bench.desk.edit(new.reply_id, "Turn off the firewall."))
    assert bad.draft is None and bench.records.draft(new.reply_id).state == S.PREPARED
    assert bench.sender.cancel(new.reply_id, "rejected:wrong_answer").state == S.CANCELLED
    assert bench.sent == []


# ------------------------------------------------------------------ each guard on its own


@pytest.mark.usefixtures("live_customers_approved")
def test_h2_scripted_approver_stays_on_test_targets_when_persons_need_not(tmp_path: Path) -> None:
    config = {**SCRIPTED, "test_targets_only": False}
    adapter = FakeReplyAdapter(tickets=[reply_ticket()])
    live = ReplyBench(tmp_path / "a", adapter=adapter, config=config)
    script = ScriptedApprover(live.replies)
    review = run(live.sender.review(live.prepare().reply_id))
    assert refused(live.sender.approve, review, script) == ("not_a_test_target",)


@pytest.mark.usefixtures("live_customers_approved")
def test_h2_adapter_checks_scripted_targets_even_if_persons_may_write_to_all(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = {**SCRIPTED, "test_targets_only": False}
    bench = ReplyBench(tmp_path / "a", config=config)
    script = ScriptedApprover(bench.replies)
    seen: list[bool] = []
    send = bench.adapter.send_customer_reply

    async def spy(request: ReplyRequest, *_: Any) -> Any:
        seen.append(request.test_only)
        return await send(request)

    monkeypatch.setattr(bench.adapter, "send_customer_reply", spy)
    review = run(bench.sender.review(bench.prepare().reply_id))
    approval = bench.sender.approve(review, script)
    run(bench.sender.send(approval.approval_id, script))
    bench.send(bench.approve(bench.prepare(TEXT + " Second.")))
    assert seen == [True, False]


def test_m1_reply_settled_during_the_last_look_is_not_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The ledger step is already taken; only the state of the draft can stop this one."""
    bench = ReplyBench(tmp_path / "a", config={"approval_ttl_sec": 900})
    draft = bench.prepare()
    approval = bench.approve(draft)
    usable = bench.sender._require_usable
    calls: list[int] = []

    def settle_before_the_last(found: Any) -> None:
        calls.append(1)
        usable(found)
        if bench.ledger.get(bench.sender._key(draft)) is not None:
            outcome = Outcome(S.NOT_SENT, "settled_elsewhere")
            bench.store.settle(draft, outcome, {S.SENDING}, bench.now)

    monkeypatch.setattr(bench.sender, "_require_usable", settle_before_the_last)
    assert refused(bench.send, approval)[0] == "no_longer_sending"
    assert len(calls) > 1 and bench.sent == []


def test_m1_unposted_reply_is_closed_in_the_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench = ReplyBench(tmp_path / "a", config={"approval_ttl_sec": 900})
    draft = bench.prepare()
    approval = bench.approve(draft)
    _suspended(bench, monkeypatch)
    bench.send(approval)
    entry = bench.ledger.get(bench.sender._key(draft))
    assert entry is not None and entry.status == "PARTIAL_FAILURE"


def test_h1_lines_never_reach_the_terminals_own_wrapping() -> None:
    lines = framed("x" * 500 + "\n" + "\u754c" * 100, "REPLY")
    wide = [sum(2 if c == "\u754c" else 1 for c in line) for line in lines]
    assert max(wide) <= 13 + 64
