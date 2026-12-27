"""T-12 review round 2: a failing audit write in a Mode B write tool closes the run once and
returns the tool's result flagged AUDIT_WRITE_FAILED; it is not re-raised or retried."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp_testkit import CLEAN, Harness
from saf_core.reliability import AuditZeroPIIViolationError
from test_t10_tools import GOOD_PROPOSAL, _correlation, _search


def test_audit_failure_closes_the_run_without_raising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    _search(h)
    calls: list[str] = []

    def broken(*_a: object, **_k: object) -> str:
        calls.append("audit")
        raise AuditZeroPIIViolationError("audit field 'x' contains a phone")

    monkeypatch.setattr(h.backend.store, "audit", broken)
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid},
    )
    assert out["status"] == "WRITTEN" and "AUDIT_WRITE_FAILED" in out["reasons"]
    # The record, then (H-01) the minimal record; the run is not finished a second time.
    assert calls == ["audit", "audit"]
    assert len(h.notes("t_clean")) == 1
    runs = h.rows("SELECT error_code, finished_at FROM workflow_runs")
    assert runs[-1]["error_code"] == "AUDIT_WRITE_FAILED" and runs[-1]["finished_at"]
