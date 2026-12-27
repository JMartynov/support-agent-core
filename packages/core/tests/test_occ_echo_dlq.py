"""T-13 TC-13-01 … TC-13-05: OCC abort, echo suppression and the dead-letter queue (ADR-008).

FakeAdapter + SQLite in ``tmp_path``; no network, no real LLM, synthetic data only.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import (
    AUTH,
    KNOWLEDGE,
    REF,
    TENANT,
    Harness,
    instant_sleep,
    make_db,
    rule_based,
    run_sync,
    settings,
    ticket,
)
from saf_adapter_sdk import CanonicalTicketBundle
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core import AgentRunner, RunOutcome, TicketEvent
from saf_core.gateway.dlq import DeadLetterQueue, EventRef
from saf_core.gateway.echo_filter import EchoCheck, is_echo
from saf_core.llm_router.fake import rule_based_responder
from saf_core.llm_router.router import FakeLLMClient, LLMRequest
from saf_core.reliability import AuditTrailWriter
from saf_core.reliability.cli import main as saf_cli
from t12_testkit import Queue

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
SUBJECT = "Cannot connect to the cluster"


def _client_entry(ticket_id: str, entry_id: str, hours: float) -> dict[str, Any]:
    return {
        "entry_id": entry_id,
        "kind": "client",
        "channel": "email",
        "author_ref": "contact_a",
        "body": "Still failing after the DNS change, same querySrv ENOTFOUND error.",
        "created_at": REF + timedelta(hours=hours),
    }


def _decision_types(h: Harness) -> list[str]:
    rows = h.rows("SELECT decision_type FROM audit_trail_decisions ORDER BY seq")
    return [str(r["decision_type"]) for r in rows]


def _ledger_rows(h: Harness) -> list[dict[str, Any]]:
    conn = h.db.connect("ledger")
    try:
        return [dict(r) for r in conn.execute("SELECT status FROM execution_ledger").fetchall()]
    finally:
        conn.close()


# ------------------------------------------------------------------ TC-13-01 OCC
def _bump_during(h: Harness, purpose: str) -> FakeLLMClient:
    """A rule-based model; while it drafts, a human changes the ticket (new version)."""

    def respond(request: LLMRequest) -> str:
        if request.purpose == purpose:
            t = h.adapter._ticket("t_occ")  # noqa: SLF001 - test-only: a human edit
            h.adapter._bump(t)  # noqa: SLF001
        return rule_based_responder(request)

    return FakeLLMClient(respond)


def test_tc_13_01_occ_version_change_aborts_before_pending(tmp_path: Path) -> None:
    h = Harness(tmp_path, [ticket("t_occ", SUBJECT, SRV)])
    h.runner.llm = _bump_during(h, "draft")
    out = h.run("t_occ")
    assert out.outcome == "STALE_CONTEXT_ABORT" and out.error_code == "STALE_CONTEXT"
    assert "stale_context_abort" in out.flags
    assert h.adapter.post_calls == 0 and h.notes("t_occ") == []  # 0 POST
    assert _ledger_rows(h) == []  # checked before the step was leased (no PENDING)
    assert _decision_types(h)[-1] == "STALE_CONTEXT_ABORT"
    record = h.rows("SELECT decision_json FROM audit_trail_decisions ORDER BY seq DESC LIMIT 1")
    assert json.loads(record[0]["decision_json"])["error_code"] == "STALE_CONTEXT"


def test_tc_13_01_partner_unchanged_version_writes_once(tmp_path: Path) -> None:
    h = Harness(tmp_path, [ticket("t_occ", SUBJECT, SRV)], llm=rule_based())
    out = h.run("t_occ")
    assert out.outcome == "SUCCEEDED" and h.adapter.post_calls == 1


# ------------------------------------------------------------------ TC-13-02 / 03 echo
def test_tc_13_02_echo_of_own_note_is_suppressed(tmp_path: Path) -> None:
    llm = rule_based()
    h = Harness(tmp_path, [ticket("t_echo", SUBJECT, SRV)], llm=llm)
    first = h.run("t_echo", "ev1")
    assert first.outcome == "SUCCEEDED" and h.adapter.post_calls == 1
    newest = h.bundle("t_echo").entries[-1]
    assert newest.is_agent_action  # the change pull_changes reports is the bot's own note
    calls_before = len(llm.requests)
    echo = h.run("t_echo", "ev2")  # a new change event caused by that note
    assert "skipped_echo" in echo.flags and echo.llm_calls == 0
    assert len(llm.requests) == calls_before  # 0 LLM calls
    assert h.adapter.post_calls == 1 and len(h.notes("t_echo")) == 1  # 0 new notes
    assert echo.already_existed and echo.note_id == first.note_id  # reports the cached note
    assert echo.final_state == "DONE" and echo.decision is None


def test_tc_13_02_agent_action_event_is_skipped_without_a_run(tmp_path: Path) -> None:
    h = Harness(tmp_path, [ticket("t_echo", SUBJECT, SRV)], llm=rule_based())
    event = TicketEvent(event_id="ev_bot", ticket_id="t_echo", is_agent_action=True)
    out = run_sync(h.runner.run(event, AUTH, REF))
    assert out.outcome == "SKIPPED" and "skipped_echo" in out.flags and out.llm_calls == 0
    assert h.rows("SELECT run_id FROM workflow_runs") == []


def test_tc_13_02_anchor_note_without_ledger_row_is_an_echo(tmp_path: Path) -> None:
    """The note was written by another worker/database: its correlation anchor proves it."""
    h = Harness(tmp_path, [ticket("t_echo", SUBJECT, SRV)], llm=rule_based())
    h.run("t_echo", "ev1")
    (tmp_path / "other").mkdir()
    other = Harness(tmp_path / "other", [], llm=rule_based())
    other.adapter = h.adapter
    other.runner.adapter = h.adapter
    out = other.run("t_echo", "ev2")
    assert out.outcome == "SKIPPED" and "skipped_echo" in out.flags and out.llm_calls == 0
    assert h.adapter.post_calls == 1


def test_tc_13_03_new_client_message_after_note_is_processed(tmp_path: Path) -> None:
    llm = rule_based()
    h = Harness(tmp_path, [ticket("t_echo", SUBJECT, SRV)], llm=llm)
    h.run("t_echo", "ev1")
    h.adapter._ticket("t_echo").entries.append(_client_entry("t_echo", "t_echo_m2", 1))  # noqa: SLF001
    calls_before = len(llm.requests)
    out = h.run("t_echo", "ev2")
    assert "skipped_echo" not in out.flags and out.outcome == "SUCCEEDED"
    assert len(llm.requests) > calls_before and h.adapter.post_calls == 2
    assert not out.already_existed


def test_tc_13_03_redelivered_event_replays_through_the_ledger(tmp_path: Path) -> None:
    """A redelivery of the trigger event is not an echo (AC-06-03 keeps working)."""
    h = Harness(tmp_path, [ticket("t_echo", SUBJECT, SRV)], llm=rule_based())
    first = h.run("t_echo", "ev1")
    again = h.run("t_echo", "ev1")
    assert "skipped_echo" not in again.flags and again.already_existed
    assert again.note_id == first.note_id and h.adapter.post_calls == 1


def _bundle(entries: list[dict[str, Any]]) -> CanonicalTicketBundle:
    return CanonicalTicketBundle.model_validate(
        {
            "ticket_id": "t1",
            "subject": "s",
            "status_ref": "open",
            "created_at": REF,
            "updated_at": REF,
            "version_token": "1",
            "entries": entries,
        }
    )


def _note(hours: float, **extra: Any) -> dict[str, Any]:
    base = {"entry_id": f"n{hours}", "kind": "internal_note", "body": "x"}
    return {**base, "created_at": REF + timedelta(hours=hours), **extra}


BOT = EchoCheck("bot_1", "saf-a")
FLAG = EchoCheck(None, "saf-a")
LEDGER = EchoCheck("bot_1", "saf-a", answered_in_ledger=True)


@pytest.mark.parametrize(
    ("entries", "check", "expected"),
    [
        ([_note(1, is_agent_action=True, correlation_id="saf-a")], FLAG, True),
        ([_note(1, author_ref="bot_1", correlation_id="saf-a")], BOT, True),
        ([_note(1, author_ref="bot_1")], LEDGER, True),
        # the bot's note answers an older message, not the newest one: process
        ([_note(1, is_agent_action=True, correlation_id="saf-old")], FLAG, False),
        # a human internal note is the newest change: process
        ([_note(1, author_ref="staff_1", correlation_id="saf-a")], BOT, False),
        ([], LEDGER, False),
    ],
)
def test_tc_13_02_echo_filter_rules(
    entries: list[dict[str, Any]], check: EchoCheck, expected: bool
) -> None:
    assert is_echo(_bundle(entries), [], check) is expected


def test_tc_13_03_status_change_by_a_human_after_the_note_is_not_an_echo() -> None:
    from saf_adapter_sdk import CanonicalAuditEvent

    bundle = _bundle([_note(1, is_agent_action=True, correlation_id="saf-a")])
    event = CanonicalAuditEvent(
        event_id="a1",
        ticket_id="t1",
        event_type="status_change",
        field="status",
        actor_ref="staff_1",
        occurred_at=REF + timedelta(hours=2),
    )
    assert not is_echo(bundle, [event], EchoCheck("bot_1", "saf-a"))
    bot_event = event.model_copy(update={"actor_ref": "bot_1"})
    assert is_echo(bundle, [bot_event], EchoCheck("bot_1", "saf-a"))


# ------------------------------------------------------------------ TC-13-04 / 05 DLQ
class PoisonAdapter(FakeAdapter):
    """A FakeAdapter whose bundle of the tickets in ``broken`` cannot be parsed."""

    broken: set[str]

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        if ticket_id in self.broken:
            raise ValueError("FAKE_ undecodable bundle payload")
        return await super().get_ticket_bundle(ticket_id)


IDS = [f"t_q{n}" for n in range(1, 6)]


def _queue_rig(tmp_path: Path) -> tuple[AgentRunner, PoisonAdapter, Queue]:
    tickets = [ticket(t, SUBJECT, SRV) for t in IDS]
    adapter = PoisonAdapter(tickets=tickets, knowledge=KNOWLEDGE)
    adapter.broken = {"t_q2"}
    runner = AgentRunner(adapter, make_db(tmp_path), settings(), rule_based())
    runner.sleep = instant_sleep
    runner.human_queue = queue = Queue()
    run_sync(runner.sync_knowledge(AUTH))
    return runner, adapter, queue


def _run_queue(runner: AgentRunner) -> dict[str, RunOutcome]:
    out = {}
    for ticket_id in IDS:
        event = TicketEvent(event_id=f"ev_{ticket_id}", ticket_id=ticket_id)
        out[ticket_id] = run_sync(runner.run(event, AUTH, REF))
    return out


def _runs(runner: AgentRunner, ticket_id: str) -> list[tuple[str, str | None]]:
    conn = runner.store._db.connect()  # noqa: SLF001 - test-only read
    try:
        rows = conn.execute(
            "SELECT fsm_state, error_code FROM workflow_runs WHERE ticket_id = ? "
            "ORDER BY started_at, rowid",
            (ticket_id,),
        ).fetchall()
    finally:
        conn.close()
    return [(str(r[0]), r[1]) for r in rows]


def test_tc_13_04_poisoned_ticket_goes_to_dead_letter_queue_keeps_flowing(
    tmp_path: Path,
) -> None:
    runner, adapter, queue = _queue_rig(tmp_path)
    rounds = [_run_queue(runner) for _ in range(3)]  # never raises: the batch continues
    for n, results in enumerate(rounds, start=1):
        assert results["t_q2"].outcome == "FAILED"
        assert results["t_q2"].error_code == "TICKET_PARSE_ERROR"
        assert results["t_q2"].final_state == ("DEAD_LETTER" if n == 3 else "DONE")
        for good in ("t_q1", "t_q3", "t_q4", "t_q5"):
            assert results[good].outcome == "SUCCEEDED"
    assert adapter.post_calls == 4  # one note per healthy ticket, none for the broken one
    assert "dead_letter" in rounds[2]["t_q2"].flags
    assert _runs(runner, "t_q2") == [
        ("DONE", "TICKET_PARSE_ERROR"),
        ("DONE", "TICKET_PARSE_ERROR"),
        ("DEAD_LETTER", "TICKET_PARSE_ERROR"),
    ]
    # a person at the first failure (issue #58) and at the last one, IDs only
    reasons = [r.reason for r in queue.requests]
    assert reasons == ["TICKET_PARSE_ERROR", "TICKET_PARSE_ERROR", "DEAD_LETTER"]
    fourth = _run_queue(runner)["t_q2"]  # dead-lettered: not processed again
    assert fourth.outcome == "SKIPPED" and fourth.error_code == "DEAD_LETTER"
    # recorded and audited as a skipped run (T-13 R1-2); not counted as another failure
    assert _runs(runner, "t_q2")[3:] == [("DONE", "DEAD_LETTER")]
    assert runner.dlq.failures(EventRef(TENANT, "t_q2", "ev_t_q2")) == 3


def test_tc_13_04_partner_failures_below_the_limit_stay_in_the_queue(tmp_path: Path) -> None:
    runner, _adapter, _queue = _queue_rig(tmp_path)
    _run_queue(runner)
    _run_queue(runner)
    ref = EventRef(TENANT, "t_q2", "ev_t_q2")
    assert runner.dlq.failures(ref) == 2 and not runner.dlq.is_dead(ref)


def test_tc_13_05_dlq_list_is_zero_pii_and_replay_reprocesses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner, adapter, _queue = _queue_rig(tmp_path)
    for _ in range(3):
        _run_queue(runner)
    db = str(tmp_path / "core.db")
    assert saf_cli(["dlq", "list", "--tenant", TENANT, "--db", db]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert len(listed) == 1
    item = listed[0]
    assert set(item) == {"run_id", "external_ticket_id", "error_code", "attempts", "created_at"}
    assert item["external_ticket_id"] == "t_q2" and item["attempts"] == 3
    assert item["error_code"] == "TICKET_PARSE_ERROR"
    raw = json.dumps(listed)
    assert SUBJECT not in raw and "querySrv" not in raw and "contact_a" not in raw  # Zero-PII

    adapter.broken = set()  # the data error was fixed
    code = saf_cli(["dlq", "replay", "--tenant", TENANT, "--run-id", item["run_id"], "--db", db])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["replayed"] == item["run_id"]
    assert runner.dlq.failures(EventRef(TENANT, "t_q2", "ev_t_q2")) == 0
    again = run_sync(runner.run(TicketEvent(event_id="ev_t_q2", ticket_id="t_q2"), AUTH, REF))
    assert again.outcome == "SUCCEEDED" and adapter.post_calls == 5
    assert saf_cli(["dlq", "list", "--tenant", TENANT, "--db", db]) == 0
    assert json.loads(capsys.readouterr().out) == []
    conn = runner.store._db.connect()  # noqa: SLF001
    try:
        replays = conn.execute(
            "SELECT run_id, decision_json FROM audit_trail_decisions "
            "WHERE decision_type = 'DLQ_REPLAY'"
        ).fetchall()
    finally:
        conn.close()
    assert [r[0] for r in replays] == [item["run_id"]]
    assert json.loads(replays[0][1])["outcome"] == "DLQ_REPLAYED"
    verdict = AuditTrailWriter(runner.store._db).verify_chain(TENANT)  # noqa: SLF001
    assert verdict.ok  # the replay is an audited, chained entry


def test_tc_13_05_partner_replay_of_unknown_or_foreign_run_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runner, _adapter, _queue = _queue_rig(tmp_path)
    for _ in range(3):
        _run_queue(runner)
    db = str(tmp_path / "core.db")
    [entry] = DeadLetterQueue(runner.store._db).entries(TENANT)  # noqa: SLF001
    assert saf_cli(["dlq", "replay", "--tenant", TENANT, "--run-id", "run_none", "--db", db]) == 1
    foreign = ["dlq", "replay", "--tenant", "tenant_other", "--run-id", entry.run_id, "--db", db]
    assert saf_cli(foreign) == 1
    missing = ["dlq", "list", "--tenant", TENANT, "--db", str(tmp_path / "missing.db")]
    assert saf_cli(missing) == 2
    capsys.readouterr()
    assert DeadLetterQueue(runner.store._db).entries(TENANT) == [entry]  # noqa: SLF001
