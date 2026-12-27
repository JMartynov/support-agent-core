"""T-12 WriteReconciler: Read-after-Timeout with bounded backoff, branch A vs B (TC-12-06…08)."""

from __future__ import annotations

import time
from datetime import timedelta
from pathlib import Path

import pytest
from saf_adapter_sdk import AdapterCapabilities, RateLimitProfile, TransientNetworkError
from saf_core.reliability import (
    AMBIGUOUS_WRITE_OUTCOME,
    LedgerStatus,
    ReconcileSettings,
)
from t12_testkit import Remote, key, rig, run, step, timeout


# ------------------------------------------------------------------ TC-12-06 / EC-12-02
def test_tc_12_06_found_on_third_lookup_after_backoff(tmp_path: Path) -> None:
    r = rig(tmp_path)
    # Lookup 1 is the check before the POST, lookup 2 the immediate one after the timeout; the
    # backoff lookups follow at +15 s, +60 s and +180 s. The note becomes visible at lookup 5,
    # the 3rd backoff attempt (a slow background commit, EC-12-02).
    remote = Remote(fail_with=timeout(), store_before_failing=True, visible_from_lookup=5)
    started = time.monotonic()
    result = run(r.reconciler(window=300).execute(step(remote)))
    assert result.status == LedgerStatus.SUCCEEDED and result.external_result_ref == "note_1"
    assert remote.posts == 1 and remote.lookups == 5  # 1 POST, 0 duplicates
    assert r.clock.sleeps == [15, 45, 120]  # backoff respected
    entry = r.ledger.get(key())
    assert entry is not None and entry.status == "SUCCEEDED" and entry.attempts == 1
    assert entry.reconcile_deadline_at == r.clock.now - timedelta(seconds=180) + timedelta(
        seconds=300
    )
    assert time.monotonic() - started < 1.0  # NFR-12-01: no real sleeping


# ------------------------------------------------------------------ TC-12-07 (branch B)
def test_tc_12_07_branch_b_not_found_is_ambiguous_and_queued(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=timeout())  # nothing stored
    result = run(r.reconciler(hard_abort=False, window=180).execute(step(remote)))
    assert result.status == "AMBIGUOUS" and r.status() == "AMBIGUOUS"
    assert remote.posts == 1  # 0 repeated POSTs
    assert sum(r.clock.sleeps) == 180 and r.clock.sleeps == [15, 45, 120]  # truncated at deadline
    assert [q.reason for q in r.queue.requests] == [AMBIGUOUS_WRITE_OUTCOME]
    assert r.queue.requests[0].correlation_id == "saf-corr-0"
    assert r.queue.requests[0].key == key()


def test_backoff_is_truncated_at_the_deadline(tmp_path: Path) -> None:
    r = rig(tmp_path)
    run(r.reconciler(window=100).execute(step(Remote(fail_with=timeout()))))
    assert r.clock.sleeps == [15, 45, 40]


def test_backoff_repeats_the_last_interval_inside_a_long_window(tmp_path: Path) -> None:
    r = rig(tmp_path)
    run(r.reconciler(window=1000).execute(step(Remote(fail_with=timeout()))))
    assert r.clock.sleeps == [15, 45, 120, 300, 300, 220]


# ------------------------------------------------------------------ TC-12-08 (branch A)
def test_tc_12_08_branch_a_not_found_is_failed_and_retry_is_safe(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=timeout())
    result = run(r.reconciler(hard_abort=True, window=180).execute(step(remote)))
    assert result.status == "FAILED" and r.status() == "FAILED"
    assert remote.posts == 1 and not r.queue.requests
    retry = Remote()  # explicit retry with the same correlation_id is allowed after the window
    again = run(r.reconciler(hard_abort=True).execute(step(retry)))
    assert again.status == "SUCCEEDED" and retry.posts == 1


def test_failing_last_lookup_stays_ambiguous_even_with_hard_abort(tmp_path: Path) -> None:
    r = rig(tmp_path)
    errors: list[Exception] = [TransientNetworkError("503")] * 4
    remote = Remote(fail_with=timeout(), lookup_errors=list(errors))
    result = run(r.reconciler(hard_abort=True, window=180).execute(step(remote)))
    assert result.status == "AMBIGUOUS"  # absence was never proven
    assert [q.reason for q in r.queue.requests] == [AMBIGUOUS_WRITE_OUTCOME]


def test_silent_write_failure_is_reconciled_too(tmp_path: Path) -> None:
    from saf_adapter_sdk import SilentWriteFailureError

    r = rig(tmp_path)
    remote = Remote(fail_with=SilentWriteFailureError("read-back 404"), store_before_failing=True)
    result = run(r.reconciler().execute(step(remote)))
    assert result.status == "SUCCEEDED" and remote.posts == 1
    assert r.clock.sleeps == []  # found by the immediate lookup after the error


def test_unexpected_exception_after_send_is_reconciled_not_failed(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=RuntimeError("connection dropped"), store_before_failing=True)
    result = run(r.reconciler().execute(step(remote)))
    assert result.status == "SUCCEEDED" and remote.posts == 1


def test_deadline_already_passed_does_one_lookup(tmp_path: Path) -> None:
    r = rig(tmp_path, lease_sec=10)
    r.ledger.acquire(key(), step(Remote()).payload_hash, "saf-corr-0")
    r.clock.advance(11)
    rec = r.reconciler(window=180)
    rec.recover_expired_leases(r.clock.now)
    r.clock.advance(10_000)  # the process was down longer than the window
    remote = Remote()
    result = run(rec.reconcile(key(), remote.lookup))
    assert result.status == "AMBIGUOUS" and remote.lookups == 1 and r.clock.sleeps == []


def test_settings_follow_adapter_capabilities() -> None:
    caps = AdapterCapabilities(
        supports_webhooks="none",
        supports_incremental_cursor=False,
        supports_internal_notes=True,
        supports_structured_timeline=False,
        supports_customer_context=False,
        supports_knowledge_write=False,
        supports_correlation_anchor=True,
        supports_optimistic_concurrency=True,
        supports_hard_abort_timeout=True,
        reconcile_window_sec=240,
        bot_actor_ref=None,
        rate_limit_profile=RateLimitProfile(
            requests_per_window=10, window_sec=1, max_concurrent_requests=1
        ),
    )
    settings = ReconcileSettings.from_capabilities(caps)
    assert settings.window_sec == 240 and settings.hard_abort
    assert settings.backoff_sec == (15, 45, 120, 300)


@pytest.mark.parametrize("bad", [(), (0,), (-1, 5)])
def test_backoff_must_be_positive(bad: tuple[float, ...]) -> None:
    with pytest.raises(ValueError):
        ReconcileSettings(180, False, bad)
