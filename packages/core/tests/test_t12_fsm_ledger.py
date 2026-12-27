"""T-12 integration into the Mode A runner: EXECUTE_WITH_LEDGER → RECONCILE → AUDIT_LOG.

Covers AC-12-01 with the adapter-sdk FakeAdapter (the HubSpot emulator run is recorded in the PR)
and the reviewer finding on FR-12-01/FR-12-02: replaying an event after an AMBIGUOUS write must
not POST again.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from core_testkit import REF, Harness, rule_based, run_sync, ticket
from saf_adapter_sdk import AdapterCapabilities
from saf_core import TicketEvent
from saf_core.reliability import AMBIGUOUS_WRITE_OUTCOME
from t12_testkit import FakeClock, Queue

CLEAN = ticket(
    "t_clean",
    "Cannot connect to the cluster",
    "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test.",
)


def harness(tmp_path: Path, faults: list[str] | None = None) -> tuple[Harness, FakeClock, Queue]:
    h = Harness(tmp_path, [CLEAN], llm=rule_based(), faults=list(faults or []))
    clock, queue = FakeClock(), Queue()
    h.runner.ledger.clock = clock
    h.runner.sleep = clock.sleep
    h.runner.human_queue = queue
    return h, clock, queue


def ledger(h: Harness) -> list[dict[str, object]]:
    return h.rows("SELECT status, attempts, reconcile_deadline_at FROM execution_ledger")


def decisions(h: Harness) -> list[str]:
    return [
        str(r["decision_type"]) for r in h.rows("SELECT decision_type FROM audit_trail_decisions")
    ]


def test_ac_12_01_timeout_after_commit_reconciles_to_succeeded(tmp_path: Path) -> None:
    h, clock, queue = harness(tmp_path, ["write_timeout_after_commit"])
    out = h.run("t_clean")
    assert out.outcome == "SUCCEEDED" and h.adapter.post_calls == 1
    assert out.note_id is not None and len(h.notes("t_clean")) == 1
    assert clock.sleeps == []  # found by the immediate lookup after the timeout
    assert [r["status"] for r in ledger(h)] == ["SUCCEEDED"]
    assert not queue.requests
    spans = [s.name for s in h.recorder.spans]
    assert "saf.fsm.execute_with_ledger" in spans and "saf.fsm.reconcile" in spans


def test_ac_12_01_timeout_not_found_is_ambiguous_queued_and_audited(tmp_path: Path) -> None:
    h, clock, queue = harness(tmp_path, ["write_timeout_before_commit"])
    out = h.run("t_clean")
    assert (out.outcome, out.error_code) == ("AMBIGUOUS", "WRITE_OUTCOME_UNKNOWN")
    assert h.adapter.post_calls == 1 and h.notes("t_clean") == []  # never a blind retry
    assert sum(clock.sleeps) == 60  # FakeAdapter reconcile_window_sec
    row = ledger(h)[0]
    assert row["status"] == "AMBIGUOUS" and row["attempts"] == 1
    assert [q.reason for q in queue.requests] == [AMBIGUOUS_WRITE_OUTCOME]
    assert queue.requests[0].correlation_id == out.correlation_id
    assert "human_review_required" in out.flags
    assert decisions(h) == ["AMBIGUOUS"]
    audit = json.loads(
        str(h.rows("SELECT decision_json FROM audit_trail_decisions")[0]["decision_json"])
    )
    assert audit["human_review_reason"] == AMBIGUOUS_WRITE_OUTCOME


@pytest.mark.parametrize("second_event", ["ev1", "ev2"])
def test_fr_12_01_replay_after_ambiguous_never_posts_again(
    tmp_path: Path, second_event: str
) -> None:
    h, _clock, _queue = harness(tmp_path, ["write_timeout_before_commit"])
    assert h.run("t_clean", "ev1").outcome == "AMBIGUOUS"
    again = h.run("t_clean", second_event)  # same ticket message: same idempotency key
    assert again.outcome == "AMBIGUOUS" and again.error_code == "WRITE_BLOCKED_AMBIGUOUS"
    assert h.adapter.post_calls == 1 and h.notes("t_clean") == []
    assert [r["status"] for r in ledger(h)] == ["AMBIGUOUS"]


def test_replay_after_success_is_a_cached_skip(tmp_path: Path) -> None:
    h, _clock, _queue = harness(tmp_path)
    first = h.run("t_clean")
    again = h.run("t_clean")
    assert first.outcome == again.outcome == "SUCCEEDED"
    assert again.already_existed and again.note_id == first.note_id
    assert h.adapter.post_calls == 1


def test_branch_a_adapter_fails_then_a_later_event_may_retry(tmp_path: Path) -> None:
    h, _clock, queue = harness(tmp_path, ["write_timeout_before_commit"])
    caps = run_sync(h.adapter.get_capabilities())
    hard: AdapterCapabilities = caps.model_copy(update={"supports_hard_abort_timeout": True})

    async def capabilities() -> AdapterCapabilities:
        return hard

    h.adapter.get_capabilities = capabilities  # type: ignore[method-assign]
    out = h.run("t_clean")
    assert (out.outcome, out.error_code) == ("FAILED", "WRITE_NOT_STORED")
    assert not queue.requests and [r["status"] for r in ledger(h)] == ["FAILED"]
    retry = h.run("t_clean", "ev2")
    assert retry.outcome == "SUCCEEDED" and h.adapter.post_calls == 2
    assert len(h.notes("t_clean")) == 1


def test_lease_recovery_then_event_reconciles_without_post(tmp_path: Path) -> None:
    h, clock, _queue = harness(tmp_path)
    first = h.run("t_clean")
    conn = h.db.connect("ledger")
    try:  # simulate a crash after PENDING: put the settled row back to an expired PENDING lease
        conn.execute(
            "UPDATE execution_ledger SET status = 'PENDING', lease_expires_at = ?",
            ((clock.now).isoformat(timespec="microseconds"),),
        )
    finally:
        conn.close()
    clock.advance(1)
    recovered = run_sync(h.runner.recover_expired_leases())
    assert len(recovered) == 1 and [r["status"] for r in ledger(h)] == ["RECONCILING"]
    again = h.run("t_clean", "ev2")
    assert again.outcome == "SUCCEEDED" and again.note_id == first.note_id
    assert h.adapter.post_calls == 1


def test_finalisations_are_audited_by_type(tmp_path: Path) -> None:
    h, _clock, _queue = harness(tmp_path)
    h.run("t_clean")
    echo = TicketEvent(event_id="e", ticket_id="t_clean", is_agent_action=True)
    assert run_sync(h.runner.run(echo, h.auth, REF)).outcome == "SKIPPED"
    assert decisions(h) == ["AUTO_INTERNAL_NOTE"]  # an echo is skipped before any audit
