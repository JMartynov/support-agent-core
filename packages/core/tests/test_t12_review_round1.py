"""T-12 review round 1: regression tests (each failed on 9478d3e)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from core_testkit import Harness, rule_based, ticket
from saf_adapter_sdk import TransientNetworkError
from saf_core.models import PolicyDecision
from saf_core.policy.engine import decide as real_decide
from saf_core.reliability import (
    AuditTrailWriter,
    AuditZeroPIIViolationError,
    LedgerStatus,
    LedgerStep,
    StepChange,
    payload_hash,
)
from saf_core.reliability.cli import main as saf_cli
from t12_testkit import (
    TENANT,
    FakeClock,
    Queue,
    Remote,
    key,
    make_db,
    rejected,
    rig,
    run,
    step,
    timeout,
)

CLEAN = ticket(
    "t_clean",
    "Cannot connect to the cluster",
    "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test.",
)


def harness(tmp_path: Path, faults: list[str] | None = None) -> Harness:
    h = Harness(tmp_path, [CLEAN], llm=rule_based(), faults=list(faults or []))
    clock = FakeClock()
    h.runner.ledger.clock = clock
    h.runner.sleep = clock.sleep
    h.runner.human_queue = Queue()
    return h


def force_action(monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    real: Callable[..., PolicyDecision] = real_decide

    def decide(*args: Any, **kwargs: Any) -> PolicyDecision:
        decision = real(*args, **kwargs)
        return decision.model_copy(update={"action": action, "reasons": [f"forced:{action}"]})

    monkeypatch.setattr("saf_core.fsm.runner.decide", decide)


def ledger_rows(h: Harness) -> list[dict[str, Any]]:
    return h.rows("SELECT status, payload_hash, correlation_id FROM execution_ledger")


# ------------------------------------------------------------------ T12-1
def test_t12_1_failed_row_is_re_leased_with_a_new_payload_hash(tmp_path: Path) -> None:
    r = rig(tmp_path)
    with pytest.raises(type(rejected())):
        run(r.reconciler().execute(step(Remote(fail_with=rejected()), body="first")))
    retry = Remote()
    result = run(r.reconciler().execute(step(retry, body="other payload")))
    assert result.status == "SUCCEEDED" and retry.posts == 1
    entry = r.ledger.get(key())
    assert entry is not None
    assert entry.payload_hash == payload_hash(
        {"action_type": "internal_note", "body": "other payload"}
    )


def test_t12_1_refused_auto_write_then_hitl_decision_is_posted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = harness(tmp_path, ["occ_version_bump"])
    first = h.run("t_clean", "ev1")
    assert first.outcome == "STALE_CONTEXT_ABORT" and ledger_rows(h)[0]["status"] == "FAILED"
    force_action(monkeypatch, "HITL_PAUSE")
    second = h.run("t_clean", "ev2")  # same message, now an escalation note
    assert (second.outcome, second.error_code) == ("SUCCEEDED", None)
    assert h.adapter.post_calls == 1 and len(h.notes("t_clean")) == 1


def test_t12_1_succeeded_then_other_decision_returns_the_cached_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = harness(tmp_path)
    first = h.run("t_clean", "ev1")
    force_action(monkeypatch, "HITL_PAUSE")
    second = h.run("t_clean", "ev2")
    assert second.outcome == "SUCCEEDED" and second.already_existed
    assert second.note_id == first.note_id and h.adapter.post_calls == 1


# ------------------------------------------------------------------ T12-2
def test_t12_2_reconcile_of_a_step_settled_elsewhere_returns_its_result(tmp_path: Path) -> None:
    r = rig(tmp_path)
    r.ledger.acquire(key(), "h", "saf-corr-0")
    r.ledger.start_reconciling(key(), 180)
    from saf_core.reliability import StepChange

    r.ledger.transition(
        key(), LedgerStatus.SUCCEEDED, {LedgerStatus.RECONCILING}, StepChange(ref="n9")
    )
    result = run(r.reconciler().reconcile(key(), Remote().lookup))
    assert result.status == "SUCCEEDED" and result.external_result_ref == "n9"


def test_t12_2_window_expiry_after_a_concurrent_success_keeps_the_note(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=timeout())
    other = r.ledger

    async def lookup(correlation_id: str) -> str | None:
        remote.lookups += 1
        if remote.lookups == 4:  # the last lookup: another worker settles the step meanwhile
            other.transition(
                key(), LedgerStatus.SUCCEEDED, {LedgerStatus.RECONCILING}, StepChange(ref="n7")
            )
        return None

    s = step(remote)
    s = LedgerStep(s.key, s.payload_hash, s.correlation_id, remote.post, lookup)
    result = run(r.reconciler(window=60).execute(s))
    assert result.status == "SUCCEEDED" and result.external_result_ref == "n7"
    assert result.error_code is None and not r.queue.requests


def test_t12_2_ambiguous_step_becomes_succeeded_when_a_later_lookup_finds_it(
    tmp_path: Path,
) -> None:
    r = rig(tmp_path)
    first = Remote(fail_with=timeout())
    assert run(r.reconciler().execute(step(first))).status == "AMBIGUOUS"
    later = Remote(stored="note_late")  # the helpdesk committed the note after the window
    result = run(r.reconciler().execute(step(later, correlation_id="saf-corr-new")))
    assert result.status == "SUCCEEDED" and result.external_result_ref == "note_late"
    assert later.posts == 0 and later.looked_up == ["saf-corr-0"]  # the row's own marker
    assert r.status() == "SUCCEEDED"


def test_t12_2_reconcile_looks_up_the_rows_correlation_id(tmp_path: Path) -> None:
    r = rig(tmp_path, lease_sec=10)
    r.ledger.acquire(key(), step(Remote()).payload_hash, "saf-corr-original")
    r.clock.advance(11)
    remote = Remote(stored="n1")
    result = run(r.reconciler().execute(step(remote, correlation_id="saf-corr-replay")))
    assert result.status == "SUCCEEDED" and remote.looked_up == ["saf-corr-original"]


# ------------------------------------------------------------------ T12-3
LUHN_VALID_ID = "4111111111111111"  # a 16-digit numeric id that happens to pass Luhn


@pytest.mark.parametrize(
    "field",
    ["ticket_id", "note_id", "external_result_ref", "kb_ids", "correlation_id", "staff_ref"],
)
def test_t12_3_numeric_ids_are_not_card_numbers(tmp_path: Path, field: str) -> None:
    trail = AuditTrailWriter(make_db(tmp_path))
    value: object = [LUHN_VALID_ID] if field == "kb_ids" else LUHN_VALID_ID
    trail.append(TENANT, "AUTO_INTERNAL_NOTE", {field: value})
    assert trail.verify_chain(TENANT).ok


def test_t12_3_ids_still_refuse_emails_and_tokens(tmp_path: Path) -> None:
    trail = AuditTrailWriter(make_db(tmp_path))
    with pytest.raises(AuditZeroPIIViolationError):
        trail.append(TENANT, "BLOCK", {"note_id": "someone@company.com"})


@pytest.mark.parametrize("phone", ["202-555-0143", "(202) 555-0143", "202.555.0143"])
def test_t12_3_phone_without_plus_in_free_text_is_refused(tmp_path: Path, phone: str) -> None:
    trail = AuditTrailWriter(make_db(tmp_path))
    with pytest.raises(AuditZeroPIIViolationError):
        trail.append(TENANT, "BLOCK", {"reasons": [f"call {phone}"]})


def test_t12_3_audit_failure_still_closes_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = harness(tmp_path)

    def broken(*_a: object, **_k: object) -> str:
        raise AuditZeroPIIViolationError("audit field 'x' contains a email")

    monkeypatch.setattr(h.runner.store, "audit", broken)
    with pytest.raises(AuditZeroPIIViolationError):
        h.run("t_clean")
    row = h.rows("SELECT fsm_state, error_code, finished_at FROM workflow_runs")[-1]
    assert row["fsm_state"] == "DONE" and row["error_code"] == "AUDIT_WRITE_FAILED"
    assert row["finished_at"] is not None


# ------------------------------------------------------------------ nits
def test_nit_outcome_and_audit_carry_the_notes_correlation_id(tmp_path: Path) -> None:
    h = harness(tmp_path)
    first = h.run("t_clean", "ev1")
    second = h.run("t_clean", "ev2")
    assert second.already_existed and second.correlation_id == first.correlation_id
    raw = h.rows("SELECT decision_json FROM audit_trail_decisions ORDER BY seq")[-1]
    assert json.loads(str(raw["decision_json"]))["correlation_id"] == first.correlation_id


def test_nit_lookup_error_before_post_of_step_1_is_partial_failure(tmp_path: Path) -> None:
    r = rig(tmp_path)
    s0 = Remote()

    async def failing_lookup(correlation_id: str) -> str | None:
        raise TransientNetworkError("503 on lookup")

    s1 = step(Remote(), 1)
    s1 = LedgerStep(s1.key, s1.payload_hash, s1.correlation_id, s1.action, failing_lookup)
    result = run(r.ledger.execute_steps([step(s0, 0), s1], r.reconciler()))
    assert result.status == "PARTIAL_FAILURE" and result.completed == (0,)
    assert result.failed == (1,) and r.status(1) == "PARTIAL_FAILURE"


def test_nit_cli_unknown_tenant_is_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = make_db(tmp_path)
    assert saf_cli(["audit", "verify", "--tenant", "nobody", "--db", str(db.path)]) == 2
    assert "no audit entries" in capsys.readouterr().err
