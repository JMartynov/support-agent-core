"""T-12 Execution Ledger: two-phase write, payload hash, lease, blocked re-sends.

TC-12-01 … TC-12-05, TC-12-13, NFR-12-02."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from saf_core.reliability import (
    ExecutionLedger,
    IdempotencyPayloadMismatchError,
    InProgressError,
    KeyParts,
    LedgerStatus,
    LedgerStep,
    idempotency_key,
    payload_hash,
)
from saf_storage_sqlite import get_ledger_step
from t12_testkit import Remote, key, rejected, rig, run, step, timeout


# ------------------------------------------------------------------ keys and hashes
def test_idempotency_key_is_canonical_and_differs_from_correlation_id() -> None:
    a = idempotency_key(KeyParts("t1", "42", "msg_hash", "wf.v1", "internal_note"))
    assert a == idempotency_key(KeyParts("t1", "42", "msg_hash", "wf.v1", "internal_note"))
    assert len(a) == 64
    assert a != idempotency_key(KeyParts("t1", "42", "msg_hash", "wf.v2", "internal_note"))
    # Field boundaries are part of the hash: ("t1", "42x") is not ("t14", "2x").
    shifted = KeyParts("t14", "2x", "", "", "")
    assert idempotency_key(KeyParts("t1", "42x", "", "", "")) != idempotency_key(shifted)


def test_payload_hash_is_canonical_json() -> None:
    assert payload_hash({"b": 1, "a": "x"}) == payload_hash({"a": "x", "b": 1})
    assert payload_hash({"a": "x"}) != payload_hash({"a": "y"})


# ------------------------------------------------------------------ TC-12-01
def test_tc_12_01_happy_path_pending_then_succeeded_with_full_sync(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote()
    seen: list[str | None] = []

    async def post_checking_pending(correlation_id: str) -> str:
        # FR-12-01: the PENDING row is committed (visible to another connection) before the POST.
        conn = r.db.connect("default")
        try:
            row = get_ledger_step(conn, *key().as_tuple())
        finally:
            conn.close()
        seen.append(None if row is None else row["status"])
        return await remote.post(correlation_id)

    s = step(remote)
    s = LedgerStep(s.key, s.payload_hash, s.correlation_id, post_checking_pending, s.lookup)
    result = run(r.reconciler().execute(s))
    assert seen == ["PENDING"]
    assert result.status == LedgerStatus.SUCCEEDED and result.external_result_ref == "note_1"
    entry = r.ledger.get(key())
    assert entry is not None and entry.status == "SUCCEEDED"
    assert entry.external_result_ref == "note_1" and entry.lease_owner == "worker-a"
    assert remote.posts == 1


def test_nfr_12_02_ledger_connection_is_synchronous_full(tmp_path: Path) -> None:
    r = rig(tmp_path)
    conn = r.ledger.connect()
    try:
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
    finally:
        conn.close()


# ------------------------------------------------------------------ TC-12-02
def test_tc_12_02_succeeded_same_payload_is_skipped_without_network(tmp_path: Path) -> None:
    r = rig(tmp_path)
    first = Remote()
    run(r.reconciler().execute(step(first)))
    again = Remote()
    result = run(r.reconciler().execute(step(again)))
    assert result.status == "SUCCEEDED" and result.skipped_duplicate
    assert result.external_result_ref == "note_1"
    assert again.posts == 0 and again.lookups == 0  # 0 network calls


# ------------------------------------------------------------------ TC-12-03
@pytest.mark.parametrize("first_fault", [None, "timeout"])
def test_tc_12_03_payload_mismatch_is_refused(tmp_path: Path, first_fault: str | None) -> None:
    r = rig(tmp_path)
    first = Remote(fail_with=timeout() if first_fault else None)
    run(r.reconciler(hard_abort=False).execute(step(first, body="original")))
    other = Remote()
    with pytest.raises(IdempotencyPayloadMismatchError):
        run(r.reconciler().execute(step(other, body="substituted body")))
    assert other.posts == 0 and other.lookups == 0


# ------------------------------------------------------------------ TC-12-04
def test_tc_12_04_active_lease_is_in_progress(tmp_path: Path) -> None:
    r = rig(tmp_path)
    owner_b = ExecutionLedger(r.db, clock=r.clock, lease_sec=120, owner="worker-b")
    entry, claimed = r.ledger.acquire(key(), "h", "saf-corr-0")
    assert claimed and entry.status == "PENDING"
    r.clock.advance(60)  # lease still valid
    remote = Remote()
    s = LedgerStep(key(), "h", "saf-corr-0", remote.post, remote.lookup)
    with pytest.raises(InProgressError):
        run(owner_b.execute(s, reconcile_window_sec=180))
    assert remote.posts == 0 and remote.lookups == 0


def test_lease_renewal_extends_expiry(tmp_path: Path) -> None:
    r = rig(tmp_path, lease_sec=30)
    entry, _ = r.ledger.acquire(key(), "h", "c")
    r.clock.advance(20)
    assert r.ledger.renew_lease(key())
    renewed = r.ledger.get(key())
    assert renewed is not None and entry.lease_expires_at is not None
    assert renewed.lease_expires_at == r.clock.now + timedelta(seconds=30)
    other = ExecutionLedger(r.db, clock=r.clock, owner="worker-b")
    assert not other.renew_lease(key())  # only the owner renews


# ------------------------------------------------------------------ TC-12-05
def test_tc_12_05_expired_lease_is_recovered_to_reconciling(tmp_path: Path) -> None:
    r = rig(tmp_path, lease_sec=60)
    r.ledger.acquire(key(), "h", "saf-corr-0")  # the worker "crashes" after PENDING
    r.ledger.acquire(key(idem="k_live"), "h", "c")
    r.clock.advance(61)
    r.ledger.acquire(key(idem="k_fresh"), "h", "c")  # lease still valid: untouched
    recovered = r.reconciler(window=180).recover_expired_leases(r.clock.now)
    assert {k.idempotency_key for k in recovered} == {"k1", "k_live"}
    assert r.status() == "RECONCILING" and r.status(idem="k_fresh") == "PENDING"
    entry = r.ledger.get(key())
    assert entry is not None and entry.attempts == 1
    assert entry.reconcile_deadline_at == r.clock.now + timedelta(seconds=180)


def test_expired_lease_seen_by_execute_reconciles_instead_of_posting(tmp_path: Path) -> None:
    r = rig(tmp_path, lease_sec=60)
    r.ledger.acquire(key(), step(Remote()).payload_hash, "saf-corr-0")
    r.clock.advance(61)
    remote = Remote(stored="note_from_crashed_worker")
    result = run(r.reconciler().execute(step(remote)))
    assert result.status == "SUCCEEDED" and result.external_result_ref == "note_from_crashed_worker"
    assert remote.posts == 0


# ------------------------------------------------------------------ TC-12-13
@pytest.mark.parametrize("status", ["RECONCILING", "AMBIGUOUS"])
def test_tc_12_13_reconciling_or_ambiguous_blocks_a_new_post(tmp_path: Path, status: str) -> None:
    r = rig(tmp_path)
    first = Remote(fail_with=timeout())
    r.ledger.acquire(key(), step(first).payload_hash, "saf-corr-0")
    r.ledger.transition(key(), LedgerStatus.RECONCILING, {LedgerStatus.PENDING})
    if status == "AMBIGUOUS":
        r.ledger.transition(key(), LedgerStatus.AMBIGUOUS, {LedgerStatus.RECONCILING})
    again = Remote()
    result = run(r.ledger.execute(step(again), reconcile_window_sec=180))
    assert result.blocked and result.status == status
    assert again.posts == 0  # never a second POST
    assert r.status() == status


def test_failed_before_send_allows_a_safe_retry(tmp_path: Path) -> None:
    r = rig(tmp_path)
    with pytest.raises(type(rejected())):
        run(r.reconciler().execute(step(Remote(fail_with=rejected()))))
    assert r.status() == "FAILED"
    retry = Remote()
    result = run(r.reconciler().execute(step(retry)))
    assert result.status == "SUCCEEDED" and retry.posts == 1


def test_existing_note_found_before_post_is_not_posted_again(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(stored="note_existing")
    result = run(r.reconciler().execute(step(remote)))
    assert result.status == "SUCCEEDED" and result.already_existed and remote.posts == 0


def test_cancelled_write_leaves_pending_for_lease_recovery(tmp_path: Path) -> None:
    r = rig(tmp_path)

    async def cancelled(correlation_id: str) -> str:
        raise asyncio.CancelledError

    s = step(Remote())
    s = LedgerStep(s.key, s.payload_hash, s.correlation_id, cancelled, s.lookup)
    with pytest.raises(asyncio.CancelledError):
        run(r.reconciler().execute(s))
    assert r.status() == "PENDING"  # the lease expires, then recovery moves it to RECONCILING
