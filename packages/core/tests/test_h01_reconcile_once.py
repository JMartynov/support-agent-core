"""H-01 core hook: ``WriteReconciler.reconcile_once`` — one lookup, no backoff sleep, for callers
that must not block (MCP Mode B tool calls). Branch rules are the same as ``reconcile``."""

from __future__ import annotations

from pathlib import Path

import pytest
from saf_adapter_sdk import TransientNetworkError
from saf_core.reliability import AMBIGUOUS_WRITE_OUTCOME, LedgerStatus
from t12_testkit import Remote, Rig, key, rig, run, step, timeout


def _unknown(r: Rig, remote: Remote, hard_abort: bool = False) -> None:
    """Leave the step RECONCILING: the POST timed out (the ledger only, no reconciler)."""
    result = run(r.ledger.execute(step(remote), reconcile_window_sec=180))
    assert result.status == LedgerStatus.RECONCILING


def test_found_settles_succeeded(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=timeout(), store_before_failing=True)
    _unknown(r, remote)
    result = run(r.reconciler().reconcile_once(key(), remote.lookup))
    assert result.status == "SUCCEEDED" and result.external_result_ref == "note_1"
    assert r.clock.sleeps == [] and remote.posts == 1


def test_not_found_before_the_deadline_stays_reconciling(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=timeout())
    _unknown(r, remote)
    result = run(r.reconciler().reconcile_once(key(), remote.lookup))
    assert result.status == "RECONCILING" and result.blocked
    assert r.status() == "RECONCILING" and r.clock.sleeps == [] and not r.queue.requests


def test_branch_b_after_the_deadline_is_ambiguous_and_queued(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=timeout())
    _unknown(r, remote)
    r.clock.advance(180)
    result = run(r.reconciler(hard_abort=False).reconcile_once(key(), remote.lookup))
    assert result.status == "AMBIGUOUS" and r.status() == "AMBIGUOUS"
    assert [q.reason for q in r.queue.requests] == [AMBIGUOUS_WRITE_OUTCOME]
    assert remote.posts == 1


def test_branch_a_after_the_deadline_is_failed(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=timeout())
    _unknown(r, remote)
    r.clock.advance(181)
    result = run(r.reconciler(hard_abort=True).reconcile_once(key(), remote.lookup))
    assert result.status == "FAILED" and not r.queue.requests


def test_branch_a_needs_a_proven_absence(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote(fail_with=timeout(), lookup_errors=[TransientNetworkError("503")] * 2)
    _unknown(r, remote)
    r.clock.advance(181)
    result = run(r.reconciler(hard_abort=True).reconcile_once(key(), remote.lookup))
    assert result.status == "AMBIGUOUS"  # the lookup failed: absence was never proven


def test_a_step_that_is_not_reconciling_is_returned_as_it_is(tmp_path: Path) -> None:
    r = rig(tmp_path)
    remote = Remote()
    run(r.ledger.execute(step(remote), reconcile_window_sec=180))
    result = run(r.reconciler().reconcile_once(key(), remote.lookup))
    assert result.status == "SUCCEEDED" and remote.lookups == 1  # only the pre-POST lookup
    with pytest.raises(ValueError):
        run(r.reconciler().reconcile_once(key(idem="missing"), remote.lookup))
