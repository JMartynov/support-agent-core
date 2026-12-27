"""H-01: Mode B note writes on the shared T-12 Execution Ledger and WriteReconciler
(H01-TC-01 … H01-TC-12). Time is injected through ``McpBackend.now`` (the ledger clock)."""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, REF, SECRETS, TENANT, Harness, entry, run_sync
from saf_adapter_sdk import AdapterCapabilities, NoteRef, TransientNetworkError, WriteResult
from saf_core.reliability import (
    AMBIGUOUS_WRITE_OUTCOME,
    ExecutionLedger,
    KeyParts,
    LedgerEntry,
    ReconcileSettings,
    StepKey,
    idempotency_key,
)
from saf_mcp_server.service import MCP_ACTION_TYPE, WORKFLOW_VERSION, note_payload_hash

GOOD_PROPOSAL = {
    "triage": {"topic": "connectivity_dns", "summary": "SRV lookup fails."},
    "draft": {
        "text": "Please check the DNS SRV record, see kb_dns_srv_01.",
        "cited_kb_ids": ["kb_dns_srv_01"],
    },
}
PROPOSE = "write_note:draft"
WINDOW = 60  # FakeAdapter.reconcile_window_sec


def _ready(h: Harness) -> str:
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t_clean"})
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"})
    return str(bundle["correlation_id"])


def _propose(h: Harness, cid: str) -> dict[str, Any]:
    args = {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid}
    return h.ok(PROPOSE, args)


def _key(cid: str) -> StepKey:
    parts = KeyParts(TENANT, "t_clean", cid, WORKFLOW_VERSION, MCP_ACTION_TYPE)
    return StepKey(TENANT, idempotency_key(parts), 0)


def _step(h: Harness, cid: str) -> LedgerEntry | None:
    return h.backend.ledger.get(_key(cid))


def _status(h: Harness, cid: str) -> str | None:
    entry_ = _step(h, cid)
    return None if entry_ is None else str(entry_.status)


def _at(h: Harness, seconds: float) -> None:
    """Move the backend's (and so the ledger's) clock."""
    moment = REF + timedelta(seconds=seconds)
    h.backend.now = lambda: moment


def _add_note(h: Harness, cid: str, note_id: str = "note_late") -> None:
    note = entry(note_id, "internal_note", "late note", -0.5)
    h.adapter._tickets["t_clean"].entries.append({**note, "correlation_id": cid})


def _audits(h: Harness) -> list[dict[str, Any]]:
    rows = h.rows("SELECT decision_json FROM audit_trail_decisions ORDER BY seq")
    return [json.loads(r["decision_json"]) for r in rows]


def _hard_abort(h: Harness) -> None:
    real = h.adapter.get_capabilities

    async def caps() -> AdapterCapabilities:
        return (await real()).model_copy(update={"supports_hard_abort_timeout": True})

    h.adapter.get_capabilities = caps  # type: ignore[method-assign]


# ------------------------------------------------------------------ H01-TC-01


def test_h01_tc_01_pending_with_lease_before_the_post_then_succeeded(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    real = h.adapter.add_internal_note
    seen: list[LedgerEntry | None] = []

    async def watching(*args: Any, **kwargs: Any) -> WriteResult:
        seen.append(_step(h, cid))
        return await real(*args, **kwargs)

    h.adapter.add_internal_note = watching  # type: ignore[method-assign]
    out = _propose(h, cid)
    assert out["status"] == "WRITTEN" and out["already_existed"] is False
    (during,) = seen
    assert during is not None and during.status == "PENDING"
    assert during.lease_owner == h.backend.ledger.owner
    assert during.lease_expires_at == REF + timedelta(seconds=h.backend.ledger.lease_sec)
    done = _step(h, cid)
    assert done is not None and done.status == "SUCCEEDED"
    assert done.external_result_ref == out["note_id"] and done.correlation_id == cid
    assert done.payload_hash == note_payload_hash("t_clean", cid)


# ------------------------------------------------------------------ H01-TC-02


def test_h01_tc_02_succeeded_step_returns_the_cached_note_without_adapter_calls(
    tmp_path: Path,
) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    first = _propose(h, cid)
    lookups: list[str] = []

    async def failing(ticket_id: str, correlation_id: str) -> NoteRef | None:
        lookups.append(correlation_id)
        raise AssertionError("no lookup for a SUCCEEDED step")

    h.adapter.find_note_by_correlation_id = failing  # type: ignore[method-assign]
    again = _propose(h, cid)
    assert again["status"] == "WRITTEN" and again["already_existed"] is True
    assert again["note_id"] == first["note_id"] and "existing_note_kept" in again["reasons"]
    assert lookups == [] and h.adapter.post_calls == 1


# ------------------------------------------------------------------ H01-TC-03


def test_h01_tc_03_timeout_after_commit_is_found_by_the_immediate_lookup(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_after_commit"])
    cid = _ready(h)
    out = _propose(h, cid)
    assert out["status"] == "WRITTEN" and out["already_existed"] is False
    assert _status(h, cid) == "SUCCEEDED" and h.adapter.post_calls == 1
    assert len(h.notes("t_clean")) == 1


# ------------------------------------------------------------------ H01-TC-04 / 05


def test_h01_tc_04_unknown_outcome_stays_reconciling_and_is_never_reposted(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    cid = _ready(h)
    first = _propose(h, cid)
    assert first["status"] == "UNKNOWN_OUTCOME" and "WRITE_OUTCOME_UNKNOWN" in first["reasons"]
    # Mode B has no background reconciler: the next step invites the same call again (review R2).
    assert "Call this tool again with the same arguments" in first["next_step"]
    assert "about 15 seconds" in first["next_step"] and "never sends it twice" in first["next_step"]
    step = _step(h, cid)
    assert step is not None and step.status == "RECONCILING"
    assert step.reconcile_deadline_at == REF + timedelta(seconds=WINDOW)
    _at(h, WINDOW - 1)
    again = _propose(h, cid)
    assert again["status"] == "UNKNOWN_OUTCOME" and _status(h, cid) == "RECONCILING"
    assert h.adapter.post_calls == 1 and h.notes("t_clean") == []


def test_h01_tc_05_a_later_call_settles_the_step_when_the_note_appears(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    cid = _ready(h)
    assert _propose(h, cid)["status"] == "UNKNOWN_OUTCOME"
    _add_note(h, cid)
    out = _propose(h, cid)
    assert out["status"] == "WRITTEN" and out["already_existed"] is True
    assert out["note_id"] == "note_late" and _status(h, cid) == "SUCCEEDED"
    assert h.adapter.post_calls == 1


# ------------------------------------------------------------------ H01-TC-06 (branch B)


def test_h01_tc_06_branch_b_after_the_window_is_ambiguous_and_never_reposted(
    tmp_path: Path,
) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    cid = _ready(h)
    _propose(h, cid)
    _at(h, WINDOW)
    out = _propose(h, cid)
    assert out["status"] == "UNKNOWN_OUTCOME" and _status(h, cid) == "AMBIGUOUS"
    assert "WRITE_BLOCKED_AMBIGUOUS" in out["reasons"]  # actionable: a human checks the ticket
    assert "check the ticket" in out["next_step"] and "by hand" in out["next_step"]
    assert "Do not call this tool again" in out["next_step"]
    assert _audits(h)[-1]["human_review_reason"] == AMBIGUOUS_WRITE_OUTCOME
    assert _audits(h)[-1]["ledger_status"] == "AMBIGUOUS"
    _at(h, WINDOW * 10)
    blocked = _propose(h, cid)
    assert (
        blocked["status"] == "UNKNOWN_OUTCOME" and "WRITE_BLOCKED_AMBIGUOUS" in blocked["reasons"]
    )
    assert h.adapter.post_calls == 1 and h.notes("t_clean") == []
    _add_note(h, cid)  # the helpdesk committed late after all
    settled = _propose(h, cid)
    assert settled["status"] == "WRITTEN" and settled["already_existed"] is True
    assert _status(h, cid) == "SUCCEEDED" and h.adapter.post_calls == 1


# ------------------------------------------------------------------ H01-TC-07 (branch A)


def test_h01_tc_07_branch_a_after_the_window_writes_again_with_the_same_anchor(
    tmp_path: Path,
) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    _hard_abort(h)
    cid = _ready(h)
    assert _propose(h, cid)["status"] == "UNKNOWN_OUTCOME"
    _at(h, WINDOW + 1)
    out = _propose(h, cid)
    assert out["status"] == "WRITTEN" and out["already_existed"] is False
    assert h.adapter.post_calls == 2 and len(h.notes("t_clean")) == 1
    bundle = run_sync(h.adapter.get_ticket_bundle("t_clean"))
    assert [e.correlation_id for e in bundle.entries if e.kind == "internal_note"] == [cid]
    assert _status(h, cid) == "SUCCEEDED"


# ------------------------------------------------------------------ H01-TC-08 (lease)


def _foreign_lease(h: Harness, cid: str) -> None:
    other = ExecutionLedger(h.backend.db, clock=lambda: REF, owner="other-process")
    _, claimed = other.acquire(_key(cid), note_payload_hash("t_clean", cid), cid)
    assert claimed


def test_h01_tc_08_valid_foreign_lease_is_in_progress(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    _foreign_lease(h, cid)
    out = _propose(h, cid)
    assert out["status"] == "IN_PROGRESS" and "WRITE_IN_PROGRESS" in out["reasons"]
    assert h.adapter.post_calls == 0 and _status(h, cid) == "PENDING"
    # Review R3: one repeat with the same arguments after about the lease time (120 s).
    assert "Call this tool again once with the same arguments" in out["next_step"]
    assert (
        "about 120 seconds" in out["next_step"] and "never sends the note twice" in out["next_step"]
    )


@pytest.mark.parametrize("note_exists", [False, True])
def test_h01_tc_08_expired_lease_is_only_reconciled(tmp_path: Path, note_exists: bool) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    _foreign_lease(h, cid)
    if note_exists:
        _add_note(h, cid)
    _at(h, h.backend.ledger.lease_sec + 1)
    out = _propose(h, cid)
    assert h.adapter.post_calls == 0
    if note_exists:
        assert out["status"] == "WRITTEN" and out["already_existed"] is True
        assert _status(h, cid) == "SUCCEEDED"
    else:
        assert out["status"] == "UNKNOWN_OUTCOME" and _status(h, cid) == "RECONCILING"


# ------------------------------------------------------------------ H01-TC-09


@pytest.mark.parametrize("stored", [False, True])
def test_h01_tc_09_unexpected_error_in_the_post_is_never_not_written(
    tmp_path: Path, stored: bool
) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    real = h.adapter.add_internal_note

    async def broken(*args: Any, **kwargs: Any) -> WriteResult:
        if stored:
            await real(*args, **kwargs)
        raise RuntimeError("FAKE unexpected failure")

    h.adapter.add_internal_note = broken  # type: ignore[method-assign]
    out = _propose(h, cid)
    if stored:
        assert out["status"] == "WRITTEN" and _status(h, cid) == "SUCCEEDED"
        assert len(h.notes("t_clean")) == 1
    else:
        assert out["status"] == "UNKNOWN_OUTCOME" and _status(h, cid) == "RECONCILING"
        assert h.rows("SELECT fsm_state FROM workflow_runs")[-1] == {"fsm_state": "RECONCILE"}


def test_h01_tc_09_unexpected_error_after_the_post_with_an_open_step_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    real = h.backend.ledger.transition

    def broken(key: StepKey, to: Any, *args: Any, **kwargs: Any) -> LedgerEntry:
        if to == "SUCCEEDED":
            raise sqlite3.OperationalError("FAKE database is locked")
        return real(key, to, *args, **kwargs)

    monkeypatch.setattr(h.backend.ledger, "transition", broken)
    out = _propose(h, cid)
    assert out["status"] == "UNKNOWN_OUTCOME" and "UNEXPECTED_WRITE_ERROR" in out["reasons"]
    assert _status(h, cid) == "PENDING" and len(h.notes("t_clean")) == 1


# ------------------------------------------------------------------ H01-TC-10


def test_h01_tc_10_refused_before_send_is_failed_and_leased_again(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    real = h.adapter.add_internal_note

    async def refused(
        ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> WriteResult:
        return WriteResult(ok=False, ticket_id=ticket_id, correlation_id=correlation_id)

    h.adapter.add_internal_note = refused  # type: ignore[method-assign]
    out = _propose(h, cid)
    assert out["status"] == "FAILED" and "WRITE_NOT_CONFIRMED" in out["reasons"]
    assert _status(h, cid) == "FAILED"
    h.adapter.add_internal_note = real  # type: ignore[method-assign]
    again = _propose(h, cid)
    assert again["status"] == "WRITTEN" and len(h.notes("t_clean")) == 1
    step = _step(h, cid)
    assert step is not None and step.status == "SUCCEEDED" and step.correlation_id == cid


# ------------------------------------------------------------------ H01-TC-11


def test_h01_tc_11_failed_audit_append_leaves_a_minimal_chain_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from saf_core.reliability import AuditZeroPIIViolationError

    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    real = h.backend.store.audit
    records: list[dict[str, Any]] = []

    def first_fails(tenant: str, run_id: str, record: Any, *a: Any) -> str:
        records.append(dict(record))
        if len(records) == 1:
            raise AuditZeroPIIViolationError("audit field 'x' contains a phone")
        return real(tenant, run_id, record, *a)

    monkeypatch.setattr(h.backend.store, "audit", first_fails)
    out = _propose(h, cid)
    assert out["status"] == "WRITTEN" and "AUDIT_WRITE_FAILED" in out["reasons"]
    (minimal,) = _audits(h)
    assert minimal["error_code"] == "AUDIT_WRITE_FAILED" and minimal["status"] == "WRITTEN"
    assert set(minimal) <= {"tool", "mode", "ticket_id", "status", "error_code"}
    runs = h.rows("SELECT error_code, finished_at FROM workflow_runs")
    assert len(runs) == 1 and runs[0]["error_code"] == "AUDIT_WRITE_FAILED"


def test_h01_tc_11_audit_that_always_fails_is_reported_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    calls: list[str] = []

    def broken(*_a: object, **_k: object) -> str:
        calls.append("audit")
        raise RuntimeError("FAKE storage failure")

    monkeypatch.setattr(h.backend.store, "audit", broken)
    out = _propose(h, cid)
    assert out["status"] == "WRITTEN" and "AUDIT_WRITE_FAILED" in out["reasons"]
    assert calls == ["audit", "audit"]  # the record, then the minimal record; no loop
    runs = h.rows("SELECT error_code, finished_at FROM workflow_runs")
    assert len(runs) == 1 and runs[0]["error_code"] == "AUDIT_WRITE_FAILED"
    assert runs[0]["finished_at"]


# ------------------------------------------------------------------ H01-TC-12


def test_h01_tc_12_audit_record_carries_the_ledger_fields(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    _propose(h, cid)
    (record,) = _audits(h)
    assert record["idempotency_key"] == _key(cid).idempotency_key
    assert record["ledger_status"] == "SUCCEEDED" and record["correlation_id"] == cid
    assert not [s for s in SECRETS if s in json.dumps(record)]


# ------------------------------------------------------------------ H01-TC-19 / 20 (review round 1)


class StaleLookups:
    """Laptop B's view of the shared helpdesk: its lookups miss a note that laptop A stored a
    moment ago (the race), while the helpdesk's own check inside the POST sees it."""

    def __init__(self, real: Any) -> None:
        self._real = real

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    async def find_note_by_correlation_id(self, ticket_id: str, correlation_id: str) -> None:
        return None


def _laptop_b(h: Harness, adapter: Any = None) -> Any:
    from saf_mcp_server.server import build_server

    return build_server(h.laptop("laptop_b", adapter))


def test_h01_tc_19_adapter_reported_existing_note_is_kept_not_written(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    server_b = _laptop_b(h, StaleLookups(h.adapter))
    args = {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid}
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"}, server_b)
    first = h.ok(PROPOSE, args)  # laptop A writes the note
    second = h.ok(PROPOSE, args, server_b)  # B's lookups miss it; the helpdesk's check finds it
    assert second["status"] == "WRITTEN" and second["already_existed"] is True
    assert second["note_id"] == first["note_id"] and "existing_note_kept" in second["reasons"]
    assert "already exists" in second["next_step"]
    assert len(h.notes("t_clean")) == 1


def test_h01_tc_20_note_of_another_laptop_wins_over_the_version_check(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    version = run_sync(h.adapter.get_ticket_version("t_clean"))
    server_b = _laptop_b(h)
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"}, server_b)
    args = {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid}
    first = h.ok(PROPOSE, {**args, "expected_version": version})  # A's note bumps the version
    assert run_sync(h.adapter.get_ticket_version("t_clean")) != version
    second = h.ok(PROPOSE, {**args, "expected_version": version}, server_b)
    assert second["status"] == "WRITTEN" and second["already_existed"] is True, second
    assert second["note_id"] == first["note_id"] and h.adapter.post_calls == 1


def test_h01_tc_20_failed_local_step_also_looks_up_before_the_version_check(
    tmp_path: Path,
) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["occ_version_bump"])
    cid = _ready(h)
    stale_version = run_sync(h.adapter.get_ticket_version("t_clean"))
    assert _propose(h, cid)["status"] == "STALE_CONTEXT"  # the helpdesk refused: step FAILED
    assert _status(h, cid) == "FAILED"
    server_b = _laptop_b(h)
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"}, server_b)
    args = {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid}
    written = h.ok(PROPOSE, args, server_b)  # laptop B writes the note
    assert written["status"] == "WRITTEN"
    again = h.ok(PROPOSE, {**args, "expected_version": stale_version})  # A: FAILED step, stale
    assert again["status"] == "WRITTEN" and again["already_existed"] is True, again
    assert again["note_id"] == written["note_id"] and len(h.notes("t_clean")) == 1
    assert _status(h, cid) == "SUCCEEDED"


# ------------------------------------------------------------------ H01-TC-21 (review round 2)

UNGROUNDED = {"triage": {"topic": "connectivity_dns"}, "draft": {"text": "Follow KB-9999."}}


@pytest.mark.parametrize("found_by", ["ledger", "lookup"])
def test_h01_tc_21_rejected_proposal_names_an_existing_note(tmp_path: Path, found_by: str) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    args = {"ticket_id": "t_clean", "content": UNGROUNDED, "correlation_id": cid}
    before = h.ok(PROPOSE, args)
    assert before["status"] == "REJECTED" and before["existing_note_id"] is None
    written = _propose(h, cid)
    if found_by == "ledger":  # a new session on the same database; the helpdesk lookup is blind
        server = _laptop_b_same_db(h)

        async def blind(ticket_id: str, correlation_id: str) -> None:
            return None

        h.adapter.find_note_by_correlation_id = blind  # type: ignore[method-assign]
    else:  # another laptop: no local step, one guarded lookup finds it
        server = _laptop_b(h)
    h.ok("read_ticket:messages", {"ticket_id": "t_clean"}, server)
    out = h.ok(PROPOSE, args, server)
    assert out["status"] == "REJECTED" and out["ungrounded_entities"] == ["KB-9999"]
    assert out["existing_note_id"] == written["note_id"]
    assert "already exists" in out["next_step"] and out["already_existed"] is False
    # Review R3: the hint never closes the case.
    assert "If it adds new content" in out["next_step"] and "go to a human" in out["next_step"]
    assert h.adapter.post_calls == 1 and len(h.notes("t_clean")) == 1


def _laptop_b_same_db(h: Harness) -> Any:
    from saf_mcp_server.server import build_server

    return build_server(h.laptop("laptop_a"))  # the same SQLite file, a fresh session


# ------------------------------------------------------------------ H01-TC-21 (review round 3)

RISKY = {
    "triage": {"topic": "connectivity_dns"},
    "draft": {"text": "I will reset your access now, see KB-9999."},
}
SUBMIT = "write_note:second_level"


def _written(h: Harness) -> tuple[str, str]:
    cid = _ready(h)
    return cid, str(_propose(h, cid)["note_id"])


def test_h01_tc_21_risky_rejected_proposal_gets_no_existing_note_hint(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid, _ = _written(h)
    args = {"ticket_id": "t_clean", "content": RISKY, "correlation_id": cid}
    out = h.ok(PROPOSE, args)
    assert out["status"] == "REJECTED" and out["ungrounded_entities"] == ["KB-9999"]
    assert out["existing_note_id"] is None and "already exists" not in out["next_step"]
    grounded = {**RISKY, "draft": {"text": "I will reset your access now."}}
    paused = h.ok(PROPOSE, {**args, "content": grounded})  # what the gate would decide
    assert paused["status"] == "HITL_PAUSE" and h.adapter.post_calls == 2


def _handoff(symptom: str) -> dict[str, Any]:
    return {"handoff": {"symptom": symptom, "facts": ["See KB-9999"], "question_for_l2": "FAKE?"}}


@pytest.mark.parametrize(
    ("summary", "hint"),
    [("SRV lookup fails", True), ("Please reset your access now", False)],
)
def test_h01_tc_21_submit_names_an_existing_note_only_for_safe_content(
    tmp_path: Path, summary: str, hint: bool
) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    safe = _handoff("SRV lookup fails")
    safe["handoff"]["facts"] = ["querySrv ENOTFOUND"]
    plan = h.ok(SUBMIT, {"ticket_id": "t_clean", "content": safe, "correlation_id": cid})
    assert plan["status"] == "DRY_RUN"  # the submit tool's own note (marker ``<cid>.plan``)
    note_id = plan["note_id"]
    args = {"ticket_id": "t_clean", "content": _handoff(summary), "correlation_id": cid}
    out = h.ok(SUBMIT, args)
    assert out["status"] == "REJECTED" and "KB-9999" in out["ungrounded_entities"], out
    assert out["existing_note_id"] == (note_id if hint else None)
    assert ("already exists" in out["next_step"]) is hint
    assert h.adapter.post_calls == 1


def test_h01_tc_21_an_open_local_step_falls_back_to_the_lookup(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    cid = _ready(h)
    _propose(h, cid)
    assert _status(h, cid) == "RECONCILING"  # an open step proves nothing either way
    args = {"ticket_id": "t_clean", "content": UNGROUNDED, "correlation_id": cid}
    out = h.ok(PROPOSE, args)
    assert out["status"] == "REJECTED" and out["existing_note_id"] is None
    _add_note(h, cid)  # the helpdesk committed late: only the lookup can know
    late = h.ok(PROPOSE, args)
    assert late["status"] == "REJECTED" and late["existing_note_id"] == "note_late"
    assert h.adapter.post_calls == 1 and _status(h, cid) == "RECONCILING"  # read-only


def test_h01_tc_21_failed_existing_note_lookup_is_ignored(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)

    async def broken(ticket_id: str, correlation_id: str) -> None:
        raise TransientNetworkError("FAKE lookup failure")

    h.adapter.find_note_by_correlation_id = broken  # type: ignore[method-assign]
    args = {"ticket_id": "t_clean", "content": UNGROUNDED, "correlation_id": cid}
    out = h.ok(PROPOSE, args)
    assert out["status"] == "REJECTED" and out["existing_note_id"] is None
    assert out["ungrounded_entities"] == ["KB-9999"]


# ------------------------------------------------------------------ H01-TC-22 (review round 3)


@pytest.mark.parametrize("ambiguous", [False, True])
def test_h01_tc_22_unexpected_error_on_an_open_step_keeps_the_row_next_step(
    tmp_path: Path, ambiguous: bool
) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    cid = _ready(h)
    _propose(h, cid)
    if ambiguous:
        _at(h, WINDOW)
        _propose(h, cid)
    status = "AMBIGUOUS" if ambiguous else "RECONCILING"
    assert _status(h, cid) == status

    async def broken(ticket_id: str, correlation_id: str) -> None:
        raise ValueError("FAKE unexpected lookup failure")

    h.adapter.find_note_by_correlation_id = broken  # type: ignore[method-assign]
    out = _propose(h, cid)
    assert out["status"] == "UNKNOWN_OUTCOME" and "UNEXPECTED_WRITE_ERROR" in out["reasons"], out
    if ambiguous:  # the branch-B step, not the generic fallback
        assert "Do not call this tool again" in out["next_step"] and "by hand" in out["next_step"]
    else:
        assert "Call this tool again with the same arguments" in out["next_step"]
    assert h.adapter.post_calls == 1 and _status(h, cid) == status


def test_h01_reconciling_step_rounds_the_wait_up() -> None:
    from saf_mcp_server.tools_write import reconciling_step

    step = reconciling_step(ReconcileSettings(window_sec=61, hard_abort=False, backoff_sec=(0.4,)))
    assert "about 1 seconds" in step and "about 2 minute(s)" in step
