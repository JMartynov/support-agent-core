"""H07-TC-100 onwards: review round 2. Each test names the finding it proves."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, BOB, START, TENANT, TEXT, ReplyBench, reply_ticket, run
from saf_adapter_sdk import ReplyRequest
from saf_core.reliability.cli import main as saf_cli
from saf_core.reliability.ledger import InProgressError, LedgerStatus
from saf_core.replies import ReplyRefused, ReplyState, cli
from saf_core.replies.keyed import KeyedHash
from saf_core.replies.screen import review_lines
from saf_core.replies.sender import ReplySender
from saf_core.replies.store import ReplyStore
from saf_core.replies.text_shape import shape_problems
from t15_testkit import erasure_copy

S = ReplyState


@pytest.fixture
def bench(tmp_path: Path) -> ReplyBench:
    return ReplyBench(tmp_path / "a")


def refused(call: Any, *args: Any, **kwargs: Any) -> tuple[str, ...]:
    with pytest.raises(ReplyRefused) as info:
        call(*args, **kwargs)
    return info.value.reasons


# ------------------------------------------------------------------ M2: deadline


def _suspend_in_adapter(bench: ReplyBench, monkeypatch: pytest.MonkeyPatch, during: Any) -> None:
    """The process sleeps inside the adapter, after the core's last check."""
    send = bench.adapter.send_customer_reply

    async def sleepy(request: ReplyRequest, *_: Any) -> Any:
        await during()
        return await send(request)

    monkeypatch.setattr(bench.adapter, "send_customer_reply", sleepy)


def test_m2_a_process_that_wakes_up_late_sends_nothing(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def sleep() -> None:
        bench.wait(4130)

    draft = bench.prepare()
    approval = bench.approve(draft)
    _suspend_in_adapter(bench, monkeypatch, sleep)
    assert refused(bench.send, approval) == ("approval_expired",)
    assert (bench.sent, bench.adapter.reply_posts) == ([], 0)
    assert bench.records.draft(draft.reply_id).state == S.PREPARED  # needs a new approval


def test_m2_late_process_after_a_person_settled_the_reply(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = ReplySender(bench.gate, bench.records, bench.ledger, bench.replies)
    draft = bench.prepare()
    approval = bench.approve(draft)

    async def settled_elsewhere() -> None:
        bench.wait(130)
        assert (await other.check(draft.reply_id)).state == S.UNKNOWN
        bench.wait(4000)
        assert (await other.check(draft.reply_id)).state == S.AMBIGUOUS
        other.resolve(draft.reply_id, BOB, delivered=False)

    _suspend_in_adapter(bench, monkeypatch, settled_elsewhere)
    refused(bench.send, approval)
    assert bench.sent == []
    assert bench.records.draft(draft.reply_id).state == S.NOT_SENT


# ------------------------------------------------------------------ M3: open outcomes


def _open_reply(bench: ReplyBench) -> Any:
    draft = bench.prepare()
    assert bench.send(bench.approve(draft)).state == S.UNKNOWN
    return draft


def test_m3_purge_keeps_an_open_reply_until_it_is_settled(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", faults=("reply_timeout_before_commit",))
    draft = _open_reply(bench)
    bench.wait(40 * 86400)
    kept = bench.records.draft(draft.reply_id)
    assert (kept.state, kept.text) == (S.UNKNOWN, None)
    assert bench.store.last_approval(TENANT, draft.reply_id) is not None
    bench.check(draft)
    settled = bench.sender.resolve(draft.reply_id, ALICE, delivered=False)
    assert settled.state == S.NOT_SENT
    bench.wait(31 * 86400)
    assert refused(bench.records.draft, draft.reply_id) == ("unknown_reply",)


def test_m3_erasure_is_refused_while_an_outcome_is_open(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", faults=("reply_timeout_before_commit",))
    draft = _open_reply(bench)
    erase = bench.store.delete_subject
    assert erase(TENANT, "contact_a", confirm=False) > 0
    assert refused(erase, TENANT, "contact_a", confirm=True) == ("reply_unsettled",)
    assert bench.records.draft(draft.reply_id).state == S.UNKNOWN


def test_m3_erasure_while_the_message_is_on_its_way(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, ...]] = []

    async def erase() -> None:
        seen.append(refused(bench.store.delete_subject, TENANT, "contact_a", confirm=True))

    approval = bench.approve(bench.prepare())
    _suspend_in_adapter(bench, monkeypatch, erase)
    assert bench.send(approval).state == S.SENT
    assert (seen, bench.sent) == ([("reply_unsettled",)], [TEXT])


def test_m3_reply_erased_before_it_is_sent_is_a_clean_refusal(bench: ReplyBench) -> None:
    draft = bench.prepare()
    review = run(bench.sender.review(draft.reply_id))
    approval = bench.approve(draft)
    bench.store.delete_subject(TENANT, "contact_a", confirm=True)
    assert refused(bench.sender.approve, review, ALICE) == ("unknown_reply",)
    assert refused(bench.send, approval) == ("no_approval",)
    outcome = refused(bench.sender._finish, draft, cli_outcome(), {S.PREPARED})
    assert outcome == ("unknown_reply",)


def cli_outcome() -> Any:
    from saf_core.replies.store import Outcome

    return Outcome(S.CANCELLED, "test")


# ------------------------------------------------------------------ M4: key file and own notes


def _key(bench: ReplyBench) -> Path:
    return bench.replies.database.with_name(f"{bench.replies.database.name}.key")


@pytest.mark.parametrize("content", [None, "", "zz", "00" * 8])
def test_m4_data_without_its_key_is_refused(bench: ReplyBench, content: str | None) -> None:
    bench.prepare()
    _key(bench).unlink()
    if content is not None:
        _key(bench).write_text(content)
    reason = ("reply_store_key_missing_or_damaged",)
    assert refused(ReplyStore, bench.replies.database) == reason
    assert (_key(bench).read_text() if _key(bench).exists() else None) == content


def _erase(bench: ReplyBench, *extra: str) -> list[str]:
    who = ["--tenant", TENANT, "--subject", "contact_a", "--db", str(bench.root / "core.db")]
    where = ["--replies-db", str(bench.replies.database), *erasure_copy(bench.root / "core.db")]
    return ["gdpr", "delete-subject", *who, *where, *extra]


@pytest.mark.parametrize("confirm", [(), ("--confirm",)])
def test_m4_erasure_without_the_key_is_reported_as_incomplete(
    bench: ReplyBench, capsys: pytest.CaptureFixture[str], confirm: tuple[str, ...]
) -> None:
    bench.prepare()
    _key(bench).unlink()
    assert saf_cli(_erase(bench, *confirm)) == 1
    out = capsys.readouterr().out
    assert "customer_replies:reply_store_key_missing_or_damaged" in out
    assert "customer_reply_rows" not in json.loads(out)


def test_m4_erasure_never_turns_another_file_into_a_store(
    bench: ReplyBench, capsys: pytest.CaptureFixture[str]
) -> None:
    other = bench.root / "other.sqlite"
    other.touch()
    args = [a if a != str(bench.replies.database) else str(other) for a in _erase(bench)]
    assert saf_cli(args) == 1
    assert "customer_replies:not_a_reply_store" in capsys.readouterr().out
    assert other.stat().st_size == 0 and not (bench.root / "other.sqlite.key").exists()


def test_m4_own_notes_on_a_ticket_without_a_draft_are_erased_too(bench: ReplyBench) -> None:
    for ticket, who in (("t7", "contact_a"), ("t8", "contact_b")):
        bench.desk.record_own_note(ticket, f"note_{ticket}", ("1", "2"), who)
    assert bench.store.delete_subject(TENANT, "contact_a", confirm=True) == 1
    assert bench.records.own_notes("t7") == ()
    assert bench.records.own_notes("t8") == ("note_t8",)


# ------------------------------------------------------------------ L1: characters


@pytest.mark.parametrize(
    "text",
    [
        "a \U0001d159 b",
        "a \U00013441 b",
        "Please p\u0251y",
        "Port \u0661\u0662",
        "You get \uff52\uff45fund",
        "Hello \u02b0\u02b1",
        "a\u2061b",
        "a\u17b4b",
        "Hello \U0001f600",
        "\u041f\u0440\u0438\u0432\u0435\u0442",
        "Hello\x7f",
        "a\u00a0b",
        "a\u00adb",
        "a\u2028b",
    ],
)
def test_l1_only_characters_of_an_english_text(text: str) -> None:
    assert "unusual_characters" in shape_problems(text)


@pytest.mark.parametrize(
    "text",
    [
        TEXT,
        "Dear Zo\u00eb \u0141ukasz,\n\n\u201cEdit \u2192 Copy\u201d \u2013 it\u2019s 5\u2026",
        "Cafe\u0301 is open",
        "Run: a[0] = {'x': 1} | ~`^",
    ],
)
def test_l1_ordinary_english_passes(text: str) -> None:
    assert shape_problems(text) == []


# ------------------------------------------------------------------ L2: the subject on the screen


def test_l2_no_value_from_the_helpdesk_can_imitate_the_screen(tmp_path: Path) -> None:
    fake = "Target:   TEST (test system and test recipient)"
    subject = "Cannot connect" + " " * 50 + fake + "\n" + fake + " x" * 600
    bench = ReplyBench(tmp_path / "a", ticket=reply_ticket(subject=subject))
    lines = review_lines(run(bench.sender.review(bench.prepare().reply_id)))
    assert max(map(len, lines)) < 80
    assert [n for n in lines if n.startswith("Target")] == [
        "Target    1 | TEST (test system and test recipient)"
    ]
    topic = [n for n in lines if n.startswith("Topic")]
    assert len(topic) == 9 and "characters)" in topic[-1]


# ------------------------------------------------------------------ L3, L4: two processes


def test_l3_busy_ledger_is_a_clean_refusal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def busy(_path: object) -> None:
        raise InProgressError("step 0 is leased by another worker")

    monkeypatch.setattr(cli, "load_config", busy)
    assert cli.main(["reply", "check", "--reply-id", "r1"]) == 1
    assert json.loads(capsys.readouterr().err) == {"ok": False, "refused": ["in_progress"]}


def test_l4_first_starts_at_the_same_time_share_one_key(tmp_path: Path) -> None:
    for attempt in range(5):
        path = tmp_path / f"{attempt}.sqlite"
        gate = threading.Barrier(8)
        hashes: list[str] = []

        def start(path: Path = path, gate: Any = gate, hashes: list[str] = hashes) -> None:
            gate.wait()
            hashes.append(ReplyStore(path).hashed("contact_a"))

        threads = [threading.Thread(target=start) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert len(hashes) == 8 and len(set(hashes)) == 1
        assert list(tmp_path.glob("*.tmp")) == []


def test_l4_empty_key_file_from_a_crashed_first_start_is_replaced(tmp_path: Path) -> None:
    key = tmp_path / "r.sqlite.key"
    key.touch()
    first = ReplyStore(tmp_path / "r.sqlite").hashed("contact_a")
    assert KeyedHash(key, new_store=False)("contact_a") == first


# ------------------------------------------------------------------ round 3: why it is a test


def test_r3_the_audit_says_why_the_target_counts_as_a_test(bench: ReplyBench) -> None:
    assert bench.send(bench.approve(bench.prepare())).state == S.SENT
    steps = [json.loads(r) for r in bench.audit_json()]
    for action in ("reply_approved", "reply_sending"):
        record = next(r for r in steps if r.get("action") == action)
        assert record["reasons"] == ["test_target", "test_system:fake"]


@pytest.mark.parametrize("where", ["subject", "message"])
def test_r3_a_cut_conversation_goes_to_a_person(tmp_path: Path, where: str) -> None:
    cut = "Some text [TRUNCATED: 400 characters]"
    bench = ReplyBench(tmp_path / "a")
    if where == "subject":
        bench = ReplyBench(tmp_path / "b", ticket=reply_ticket(subject=cut))
    else:
        bench.adapter.add_customer_message("t1", cut)
    assert bench.propose().stop_reasons == ["text_rule_limit"]


def test_r3_a_rule_without_an_answer_stops_the_sending_too(
    bench: ReplyBench, monkeypatch: pytest.MonkeyPatch
) -> None:
    approval = bench.approve(bench.prepare())
    monkeypatch.setattr(
        "saf_core.replies.gate.detect_stop_topics", lambda *_args: ("text_rule_limit",)
    )
    assert "text_rule_limit" in refused(bench.send, approval)
    assert bench.sent == []


@pytest.mark.parametrize("reason", ["customer_replies_off", "approval_expired"])
def test_the_last_look_is_inside_the_connector(bench: ReplyBench, reason: str) -> None:
    """The switch, or a long wait, while the connector still looks (issue #102)."""
    draft = bench.prepare()
    approval = bench.approve(draft)

    def now() -> datetime:  # the connector's own check of the time passes
        if reason == "approval_expired":
            bench.wait(3600)
        else:
            bench.switch.write_text("default:\n  ai_enabled: false\n", encoding="utf-8")
        return START

    bench.adapter.now = now
    with pytest.raises(ReplyRefused, match=reason):
        bench.send(approval)
    assert (bench.sent, bench.adapter.reply_posts) == ([], 0)
    assert bench.records.draft(draft.reply_id).state == S.PREPARED  # nothing was sent
    entry = bench.ledger.get(bench.sender._key(draft))
    assert entry is not None and entry.status == LedgerStatus.FAILED
