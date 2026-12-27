"""T-12 review round 2: regression tests (each failed on 2e1d782)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from core_testkit import Harness, rule_based, run_sync, ticket
from saf_adapter_sdk import WriteResult
from saf_core.reliability import (
    REFUSED_BEFORE_SEND,
    AuditTrailWriter,
    LedgerStep,
    WriteNotConfirmedError,
    WriteReconciler,
)
from saf_core.reliability.cli import main as saf_cli
from saf_storage_sqlite import chain_head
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

NOT_CONFIRMED = (*REFUSED_BEFORE_SEND, WriteNotConfirmedError)  # as the gateway's WRITE_REFUSED
CLEAN = ticket(
    "t_clean",
    "Cannot connect to the cluster",
    "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test.",
)


def harness(tmp_path: Path) -> Harness:
    h = Harness(tmp_path, [CLEAN], llm=rule_based())
    clock = FakeClock()
    h.runner.ledger.clock = clock
    h.runner.sleep = clock.sleep
    return h


# ------------------------------------------------------------------ R2-1 (a)
def test_r2_1a_ok_write_without_note_id_is_sent_not_refused(tmp_path: Path) -> None:
    h = harness(tmp_path)
    original = h.adapter.add_internal_note

    async def no_id(*args: Any, **kwargs: Any) -> WriteResult:
        result = await original(*args, **kwargs)
        return result.model_copy(update={"note_id": None})  # stored, but no id returned

    h.adapter.add_internal_note = no_id  # type: ignore[method-assign]
    first = h.run("t_clean", "ev1")
    assert first.outcome == "SUCCEEDED" and first.note_id is not None  # found by lookup
    assert h.rows("SELECT status FROM execution_ledger") == [{"status": "SUCCEEDED"}]
    second = h.run("t_clean", "ev2")
    assert second.already_existed and len(h.notes("t_clean")) == 1 and h.adapter.post_calls == 1


# ------------------------------------------------------------------ R2-1 (b)
def test_r2_1b_retry_after_failed_keeps_the_first_correlation_id(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(
        fail_with=WriteNotConfirmedError("no confirmation"), store_before_failing=True, per_cid=True
    )
    with pytest.raises(WriteNotConfirmedError):
        run(r.reconciler().execute(step(remote, correlation_id="cid-A"), refused=NOT_CONFIRMED))
    assert r.status() == "FAILED" and remote.by_cid == {"cid-A": "note_1"}
    remote.fail_with = None
    result = run(r.reconciler().execute(step(remote, correlation_id="cid-B")))
    assert result.status == "SUCCEEDED" and result.already_existed
    assert result.correlation_id == "cid-A" and remote.posts == 1  # exactly one note
    assert remote.looked_up[-1] == "cid-A"


def test_r2_1b_retry_posts_with_the_stored_correlation_id(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=rejected(), per_cid=True)
    with pytest.raises(type(rejected())):
        run(r.reconciler().execute(step(remote, correlation_id="cid-A")))
    remote.fail_with = None
    result = run(r.reconciler().execute(step(remote, correlation_id="cid-B")))
    assert result.status == "SUCCEEDED" and remote.posted_with == ["cid-A", "cid-A"]


# ------------------------------------------------------------------ R2-1 (c)
def test_r2_1c_lost_lease_before_post_never_posts(tmp_path: Path) -> None:
    r = rig(tmp_path, lease_sec=30)
    other = WriteReconciler(r.ledger, r.reconciler().settings, sleep_fn=r.clock.sleep)
    remote = Remote()

    async def slow_lookup(correlation_id: str) -> str | None:
        remote.lookups += 1
        if remote.lookups == 1:  # the check before the POST outlives the lease
            r.clock.advance(31)
            other.recover_expired_leases(r.clock.now)
        return None

    s = step(remote)
    s = LedgerStep(s.key, s.payload_hash, s.correlation_id, remote.post, slow_lookup)
    result = run(r.reconciler(window=60).execute(s))
    assert remote.posts == 0 and result.status == "AMBIGUOUS"


# ------------------------------------------------------------------ R2-2
@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("content_hash", "4111111111111111"),  # an all-digit hash prefix that passes Luhn
        ("text_hash", "5555555555554444"),
        ("ungrounded_entity_hashes", ["4111111111111111"]),
        ("input_snapshot_hash", "4012888888881881"),
    ],
)
def test_r2_2_hash_values_skip_digit_checks(tmp_path: Path, name: str, value: object) -> None:
    trail = AuditTrailWriter(make_db(tmp_path))
    trail.append(TENANT, "AUTO_INTERNAL_NOTE", {name: value})
    assert trail.verify_chain(TENANT).ok


def test_r2_2_free_text_card_numbers_are_still_refused(tmp_path: Path) -> None:
    from saf_core.reliability import AuditZeroPIIViolationError

    trail = AuditTrailWriter(make_db(tmp_path))
    with pytest.raises(AuditZeroPIIViolationError):
        trail.append(TENANT, "BLOCK", {"reasons": ["card 4111 1111 1111 1111"]})


# ------------------------------------------------------------------ nits
def test_nit_partial_failure_is_written_directly(tmp_path: Path) -> None:
    r = rig(tmp_path)
    seen: list[str | None] = []
    ledger = r.ledger
    original = ledger.transition

    def spy(*args: Any, **kwargs: Any) -> Any:
        entry = original(*args, **kwargs)
        seen.append(str(entry.status))
        return entry

    ledger.transition = spy  # type: ignore[method-assign]
    s1 = Remote(fail_with=rejected())
    result = run(ledger.execute_steps([step(Remote(), 0), step(s1, 1)], r.reconciler()))
    assert result.status == "PARTIAL_FAILURE" and r.status(1) == "PARTIAL_FAILURE"
    assert "FAILED" not in seen  # never a FAILED (re-leasable) moment for step 1


def test_nit_cli_detects_a_deleted_tail_with_an_anchor(tmp_path: Path) -> None:
    db = make_db(tmp_path)
    trail = AuditTrailWriter(db)
    for n in range(3):
        trail.append(TENANT, "BLOCK", {"llm_calls": n})
    conn = db.connect("ledger")
    try:
        head, count = chain_head(conn, TENANT)
        conn.execute("DROP TRIGGER audit_trail_decisions_no_delete")
        conn.execute("DELETE FROM audit_trail_decisions WHERE seq = 3")
    finally:
        conn.close()
    base = ["audit", "verify", "--tenant", TENANT, "--db", str(db.path)]
    assert saf_cli(base) == 0  # without an anchor a cut tail is not visible
    assert saf_cli([*base, "--expected-head", head]) == 1
    assert saf_cli([*base, "--expected-count", str(count)]) == 1


def test_nit_ambiguous_settled_later_withdraws_the_human_request(tmp_path: Path) -> None:
    r = rig(tmp_path)
    assert run(r.reconciler().execute(step(Remote(fail_with=timeout())))).status == "AMBIGUOUS"
    later = Remote(stored="note_late")
    assert run(r.reconciler().execute(step(later))).status == "SUCCEEDED"
    assert [w.reason for w in r.queue.withdrawn] == ["AMBIGUOUS_WRITE_OUTCOME"]
    assert r.queue.withdrawn[0].key == key()


def test_nit_runner_withdraws_the_queued_review_when_ambiguous_settles(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], llm=rule_based(), faults=["write_timeout_before_commit"])
    h.runner.sleep = FakeClock().sleep
    h.runner.human_queue = queue = Queue()
    assert h.run("t_clean", "ev1").outcome == "AMBIGUOUS"
    assert [q.reason for q in queue.requests] == ["AMBIGUOUS_WRITE_OUTCOME"]
    conn = h.db.connect("ledger")  # the helpdesk committed the note late: make it findable
    try:
        cid = str(conn.execute("SELECT correlation_id FROM execution_ledger").fetchone()[0])
    finally:
        conn.close()
    run_sync(h.adapter.add_internal_note("t_clean", "late note", cid, None))
    again = h.run("t_clean", "ev2")
    assert again.outcome == "SUCCEEDED" and "human_review_required" not in again.flags
    assert [w.correlation_id for w in queue.withdrawn] == [cid]
