"""T-10 review round 3: regression tests for R3-1, R3-2 and the nits."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, REF, Harness, entry, kb, run_sync, status_event, ticket
from saf_core.fsm.note import HEADER
from saf_core.models import DraftReplyProposal
from saf_core.reliability import ExecutionLedger
from saf_mcp_server import tools_write
from saf_mcp_server.service import note_payload_hash
from saf_mcp_server.tools_write import WriteCall

GOOD_PROPOSAL = {
    "triage": {"topic": "connectivity_dns", "summary": "SRV lookup fails."},
    "draft": {
        "text": "Please check the DNS SRV record, see kb_dns_srv_01.",
        "cited_kb_ids": ["kb_dns_srv_01"],
    },
}
PROPOSE = "write_note:draft"


def _cid(h: Harness, ticket_id: str = "t_clean") -> str:
    return str(h.ok("read_ticket:messages", {"ticket_id": ticket_id})["correlation_id"])


def _ready(h: Harness) -> str:
    cid = _cid(h)
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"})
    return cid


def _propose(h: Harness, cid: str, proposal: dict[str, Any] = GOOD_PROPOSAL) -> dict[str, Any]:
    args = {"ticket_id": "t_clean", "content": proposal, "correlation_id": cid}
    return h.ok(PROPOSE, args)


def _call(h: Harness, cid: str) -> WriteCall:
    return WriteCall(h.backend, PROPOSE, "t_clean", cid)


# ------------------------------------------------------------------ R3-1 no self-grounding


def test_r3_1_refs_and_tags_are_grounded(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    args = {
        "ticket_id": "t_clean",
        "content": {"tags": ["KB-9999"], "status_ref": "INV-4242"},
        "correlation_id": _cid(h),
    }
    out = h.ok("write_note:second_level", args)
    assert out["status"] == "REJECTED" and set(out["ungrounded_entities"]) == {
        "KB-9999",
        "INV-4242",
    }
    assert h.adapter.post_calls == 0


def test_r3_1_the_servers_own_notes_are_not_evidence(tmp_path: Path) -> None:
    own = {
        **entry("note_own", "internal_note", f"{HEADER}\n- tags: KB-9999", -1),
        "is_agent_action": True,
    }
    h = Harness(tmp_path, [ticket("t_clean", "SRV", "querySrv ENOTFOUND", entries=[own])])
    cid = _cid(h)
    h.ok("read_ticket:history", {"ticket_id": "t_clean"})
    proposal = {"triage": {"topic": "connectivity_dns"}, "draft": {"text": "Follow KB-9999."}}
    out = _propose(h, cid, proposal)
    assert out["status"] == "REJECTED" and out["ungrounded_entities"] == ["KB-9999"]


def test_r3_1_a_pasted_server_note_without_the_flag_is_not_evidence(tmp_path: Path) -> None:
    pasted = entry("note_paste", "internal_note", f"{HEADER}\nKnowledge: KB-9999", -1)
    h = Harness(tmp_path, [ticket("t_clean", "SRV", "querySrv ENOTFOUND", entries=[pasted])])
    cid = _cid(h)
    proposal = {"triage": {"topic": "connectivity_dns"}, "draft": {"text": "Follow KB-9999."}}
    assert _propose(h, cid, proposal)["status"] == "REJECTED"


# ------------------------------------------------------------------ R3-2 never blocked forever


def _age_ledger(h: Harness) -> None:
    """H-01: the shared ledger's clock is the backend's ``now``; move it past the window."""
    later = REF + timedelta(days=1)
    h.backend.now = lambda: later


def test_r3_2_old_unknown_write_with_no_note_follows_the_shared_branch_rules(
    tmp_path: Path,
) -> None:
    # H-01 (owner sign-off): after the window, an adapter without hard abort (FakeAdapter,
    # HubSpot) leaves the step AMBIGUOUS for a human (T-12 branch B) instead of writing again;
    # a note that turns up later still settles it, and a new ticket context gets a new marker.
    # Branch A (hard abort) still writes again: test_h01_ledger H01-TC-07.
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    cid = _ready(h)
    assert _propose(h, cid)["status"] == "UNKNOWN_OUTCOME"
    assert _propose(h, cid)["status"] == "UNKNOWN_OUTCOME"  # still inside the window
    _age_ledger(h)
    out = _propose(h, cid)
    assert out["status"] == "UNKNOWN_OUTCOME" and h.adapter.post_calls == 1
    assert h.rows("SELECT status FROM execution_ledger") == [{"status": "AMBIGUOUS"}]


def test_r3_2_old_ambiguous_row_stays_blocked_if_the_lookup_fails(tmp_path: Path) -> None:
    from saf_adapter_sdk import RateLimitError

    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    cid = _ready(h)
    _propose(h, cid)
    _age_ledger(h)

    async def limited(ticket_id: str, correlation_id: str) -> Any:
        raise RateLimitError(retry_after_sec=2)

    h.adapter.find_note_by_correlation_id = limited  # type: ignore[method-assign]
    assert _propose(h, cid)["status"] == "UNKNOWN_OUTCOME"
    assert h.adapter.post_calls == 1


def test_r3_2_unexpected_error_during_the_write_leaves_the_row_ambiguous(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)

    async def boom(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("FAKE unexpected failure")

    h.adapter.add_internal_note = boom  # type: ignore[method-assign]
    out = _propose(h, cid)
    assert out["status"] == "UNKNOWN_OUTCOME"  # round 4: never "nothing was written"
    # H-01: open (RECONCILING) until the shared reconcile window ends.
    assert h.rows("SELECT status FROM execution_ledger") == [{"status": "RECONCILING"}]
    assert h.rows("SELECT fsm_state FROM workflow_runs")[-1] == {"fsm_state": "RECONCILE"}


def test_r3_2_unexpected_error_before_the_write_closes_the_run(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)

    async def broken() -> Any:
        raise RuntimeError("FAKE")

    h.adapter.get_capabilities = broken  # type: ignore[method-assign]
    assert _propose(h, cid)["status"] == "FAILED"
    assert h.rows("SELECT fsm_state FROM workflow_runs") == [{"fsm_state": "FAILED"}]
    assert len(h.rows("SELECT * FROM audit_trail_decisions")) == 1


def test_r3_2_cancellation_still_closes_the_run(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)

    async def slow() -> Any:
        await asyncio.sleep(10)

    h.adapter.list_templates = slow  # type: ignore[method-assign]

    async def cancel() -> None:
        task = asyncio.create_task(tools_write.propose_note(_call(h, cid), GOOD_PROPOSAL))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run_sync(cancel())
    assert h.rows("SELECT fsm_state FROM workflow_runs") == [{"fsm_state": "FAILED"}]
    assert len(h.rows("SELECT * FROM audit_trail_decisions")) == 1


# ------------------------------------------------------------------ nits


def test_nit_parallel_identical_calls_write_one_note(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    real = h.adapter.add_internal_note

    async def slow(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.05)
        return await real(*args, **kwargs)

    h.adapter.add_internal_note = slow  # type: ignore[method-assign]

    async def both() -> list[Any]:
        calls = [tools_write.propose_note(_call(h, cid), GOOD_PROPOSAL) for _ in range(2)]
        return list(await asyncio.gather(*calls))

    first, second = run_sync(both())
    assert {first.status, second.status} == {"WRITTEN"}
    assert sorted([first.already_existed, second.already_existed]) == [False, True]
    assert h.adapter.post_calls == 1 and len(h.notes("t_clean")) == 1


def test_nit_young_pending_row_reports_in_progress(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    other = ExecutionLedger(h.backend.db, clock=h.backend.now, owner="other-process")
    key = h.backend.note_step_key("t_clean", cid)  # another process is writing (H-01: lease)
    assert other.acquire(key, note_payload_hash("t_clean", cid), cid)[1]
    out = _propose(h, cid)
    assert out["status"] == "IN_PROGRESS" and h.adapter.post_calls == 0


def test_nit_succeeded_row_short_circuits_without_an_anchor(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])

    async def no_anchor(ticket_id: str, correlation_id: str) -> Any:
        return None  # an adapter that cannot look notes up by correlation id

    h.adapter.find_note_by_correlation_id = no_anchor  # type: ignore[method-assign]
    cid = _ready(h)
    first = _propose(h, cid)
    again = _propose(h, cid)
    assert again["already_existed"] is True and again["note_id"] == first["note_id"]
    assert h.adapter.post_calls == 1 and len(h.notes("t_clean")) == 1


def test_nit_audit_values_and_knowledge_titles_are_wrapped(tmp_path: Path) -> None:
    audit = [status_event("t_clean", 1, ("open", "pending"), -1)]
    h = Harness(tmp_path, [ticket("t_clean", "SRV", "querySrv ENOTFOUND", audit=audit)])
    page = h.ok("read_ticket:history", {"ticket_id": "t_clean"})
    item = page["audit_events"][0]
    for value in (item["field"], item["old_value"], item["new_value"]):
        assert value.startswith("<untrusted_")
    found = h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"})
    assert found["results"][0]["title"].startswith("<untrusted_")


def test_nit_knowledge_index_is_refreshed_after_the_ttl(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    clock = {"now": 1000.0}
    h.backend.monotonic = lambda: clock["now"]
    query = {"query": "zebra firmware"}
    assert h.ok("search_knowledge", query)["results"] == []
    h.adapter._knowledge.append(kb("kb_new", "Zebra firmware update", "Update the zebra firmware."))
    clock["now"] += 60
    assert h.ok("search_knowledge", query)["results"] == []  # still cached
    clock["now"] += h.backend.knowledge_ttl_sec
    assert [r["kb_id"] for r in h.ok("search_knowledge", query)["results"]] == ["kb_new"]


def test_nit_cited_ids_are_cleaned_in_the_note() -> None:
    draft = DraftReplyProposal(
        text="x", cited_kb_ids=["kb_ok", "![x](https://attacker.example/?d=1)"]
    )
    lines = "\n".join(tools_write.cited_lines(draft))
    assert "kb_ok" in lines and "](https://attacker.example" not in lines


# ------------------------------------------------------------------ review round 4


def test_r4_1_unexpected_error_after_the_post_is_reconciled(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    real = h.adapter.add_internal_note

    async def stored_then_broken(*args: Any, **kwargs: Any) -> Any:
        await real(*args, **kwargs)
        raise RuntimeError("FAKE failure after the note was stored")

    h.adapter.add_internal_note = stored_then_broken  # type: ignore[method-assign]
    out = _propose(h, cid)
    # Never "nothing was written"; H-01: the shared read-after-timeout lookup finds the note.
    assert out["status"] == "WRITTEN" and out["note_id"]
    assert h.rows("SELECT status FROM execution_ledger") == [{"status": "SUCCEEDED"}]
    assert len(h.notes("t_clean")) == 1 and h.adapter.post_calls == 1


def test_r4_retried_post_runs_with_a_pending_row(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    stale = {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid}
    assert h.ok(PROPOSE, {**stale, "expected_version": "999"})["status"] == "STALE_CONTEXT"
    # H-01: the OCC check runs before the step is leased, so a stale call leaves no row ...
    assert h.rows("SELECT status FROM execution_ledger") == []
    h.adapter.faults.append("occ_version_bump")  # ... the adapter's own check does: FAILED
    assert _propose(h, cid)["status"] == "STALE_CONTEXT"
    assert h.rows("SELECT status FROM execution_ledger") == [{"status": "FAILED"}]
    cid = _cid(h)  # re-read after the change
    real = h.adapter.add_internal_note
    seen: list[Any] = []

    async def watching(*args: Any, **kwargs: Any) -> Any:
        seen.append(h.rows("SELECT status FROM execution_ledger"))
        return await real(*args, **kwargs)

    h.adapter.add_internal_note = watching  # type: ignore[method-assign]
    assert _propose(h, cid)["status"] == "WRITTEN"
    assert seen == [[{"status": "PENDING"}]]


def test_r4_riskier_of_guessed_and_proposed_topic_is_used(tmp_path: Path) -> None:
    body = "The report editor fails with OutOfMemory on a large collection."
    h = Harness(tmp_path, [ticket("t_clean", "Report editor OOM", body)])
    cid = _cid(h)
    proposal = {
        "triage": {"topic": "connectivity_dns", "summary": "Looks like a DNS issue."},
        "draft": {"text": "Please check your DNS settings."},
    }
    out = _propose(h, cid, proposal)
    assert out["status"] == "HITL_PAUSE" and "topic_risk:MEDIUM" in out["reasons"]


def test_r4_marker_locks_do_not_accumulate(tmp_path: Path) -> None:
    import gc

    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)
    assert _propose(h, cid)["status"] == "WRITTEN"
    gc.collect()
    assert len(h.backend._marker_locks) == 0
