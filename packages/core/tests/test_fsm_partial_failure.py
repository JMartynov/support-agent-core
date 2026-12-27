"""T-12 multi-step checkpoints: PARTIAL_FAILURE without repeating or compensating (TC-12-09)."""

from __future__ import annotations

from pathlib import Path

import pytest
from saf_core.reliability import PARTIAL_FAILURE_REASON, LedgerStatus
from t12_testkit import Remote, rejected, rig, run, step, timeout


def test_tc_12_09_step_1_rejected_is_partial_failure_and_rerun_skips_step_0(
    tmp_path: Path,
) -> None:
    r = rig(tmp_path)
    s0, s1 = Remote(), Remote(fail_with=rejected())
    rec = r.reconciler()
    result = run(r.ledger.execute_steps([step(s0, 0), step(s1, 1)], rec))
    assert result.status == LedgerStatus.PARTIAL_FAILURE
    assert result.completed == (0,) and result.failed == (1,) and result.not_started == ()
    assert r.status(0) == "SUCCEEDED" and r.status(1) == "PARTIAL_FAILURE"
    assert [q.reason for q in r.queue.requests] == [PARTIAL_FAILURE_REASON]
    # Re-run: step 0 is not repeated, step 1 is not re-sent, the operation stays PARTIAL_FAILURE.
    again0, again1 = Remote(), Remote()
    rerun = run(r.ledger.execute_steps([step(again0, 0), step(again1, 1)], rec))
    assert rerun.status == "PARTIAL_FAILURE" and rerun.completed == (0,)
    assert rerun.failed == (1,)
    assert again0.posts == again1.posts == 0 and s0.posts == 1


def test_ec_12_05_restart_resumes_from_step_1(tmp_path: Path) -> None:
    r = rig(tmp_path)
    s0 = Remote()
    run(r.reconciler().execute(step(s0, 0)))  # step 0 done, then the process stopped
    again0, s1, s2 = Remote(), Remote(), Remote()
    result = run(
        r.ledger.execute_steps([step(again0, 0), step(s1, 1), step(s2, 2)], r.reconciler())
    )
    assert result.status == "SUCCEEDED" and result.completed == (0, 1, 2)
    assert result.results[0].skipped_duplicate
    assert again0.posts == 0 and s1.posts == 1 and s2.posts == 1


def test_ambiguous_later_step_is_partial_failure_and_keeps_ambiguous_row(tmp_path: Path) -> None:
    r = rig(tmp_path)
    s0, s1, s2 = Remote(), Remote(fail_with=timeout()), Remote()
    result = run(r.ledger.execute_steps([step(s0, 0), step(s1, 1), step(s2, 2)], r.reconciler()))
    assert result.status == "PARTIAL_FAILURE" and result.failed == (1,)
    assert result.not_started == (2,) and s2.posts == 0
    assert r.status(1) == "AMBIGUOUS"  # the unknown outcome is kept for the human
    reasons = [q.reason for q in r.queue.requests]
    assert reasons == ["AMBIGUOUS_WRITE_OUTCOME"]  # queued once (review T12-R3)


def test_failure_of_step_0_is_not_partial(tmp_path: Path) -> None:
    r = rig(tmp_path)
    s0, s1 = Remote(fail_with=rejected()), Remote()
    result = run(r.ledger.execute_steps([step(s0, 0), step(s1, 1)], r.reconciler()))
    assert result.status == "FAILED" and result.completed == () and s1.posts == 0
    assert result.results[0].error_code == "ValidationAdapterError"


def test_steps_must_share_one_key_and_be_numbered(tmp_path: Path) -> None:
    r = rig(tmp_path)
    with pytest.raises(ValueError):
        run(r.ledger.execute_steps([step(Remote(), 1)], r.reconciler()))
    with pytest.raises(ValueError):
        bad = [step(Remote(), 0), step(Remote(), 1, idem="other")]
        run(r.ledger.execute_steps(bad, r.reconciler()))
