"""T-12 review round 3: regression tests (each failed on 09d8d79)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from core_testkit import Harness, rule_based, ticket
from saf_core.reliability import AuditTrailWriter, AuditZeroPIIViolationError
from t12_testkit import TENANT, Remote, make_db, rig, run, step, timeout

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."


def _long_ticket(chars: int = 6297) -> dict[str, Any]:
    filler = " Steps tried so far: restarted the client and checked the network again."
    body = (SRV + filler * (chars // len(filler) + 1))[:chars]
    return ticket("t_long", "Cannot connect to the cluster", body)


# ------------------------------------------------------------------ R3-1
def test_r3_1_trimmed_bundle_never_leads_to_a_second_note(tmp_path: Path) -> None:
    """The reviewer's probe: one 6,297-char client message plus the bot's note exceed the cap.
    Since round 5 trimming keeps the customer message (cut) and drops the note, so the repeat
    finds the message's SUCCEEDED step: the cached note, never a second one."""
    h = Harness(tmp_path, [_long_ticket()], llm=rule_based())
    first = h.run("t_long", "ev1")
    assert first.outcome == "SUCCEEDED" and h.adapter.post_calls == 1
    bundle = h.bundle("t_long")
    assert bundle.older_entries_omitted >= 1
    assert [e.entry_id for e in bundle.entries] == ["t_long_e0"]  # the note was dropped
    second = h.run("t_long", "ev2")
    assert h.adapter.post_calls == 1 and second.already_existed  # exactly one note


def test_r3_1_key_ignores_a_bundle_dependent_body_cut(tmp_path: Path) -> None:
    """The newest client entry cut to a different length (the bundle around it changed) keeps
    the same ledger key: a later event is not a new message."""
    from saf_core.fsm.ledger_write import last_message_hash

    h = Harness(tmp_path, [_long_ticket(12000)], llm=rule_based())
    bundle = h.bundle("t_long")
    newest = bundle.entries[-1]
    cut = newest.model_copy(update={"body": newest.body[:500]})
    other = bundle.model_copy(update={"entries": [cut]})
    assert last_message_hash(bundle) == last_message_hash(other)


# test_r3_1_bundle_without_a_client_entry_is_skipped: superseded by R7-2 (a ticket without
# entries is keyed on the ticket and answered once), see test_t12_review_round7.py.


# ------------------------------------------------------------------ nits
def test_nit_hex_looking_value_in_free_text_is_checked(tmp_path: Path) -> None:
    trail = AuditTrailWriter(make_db(tmp_path))
    with pytest.raises(AuditZeroPIIViolationError):
        trail.append(TENANT, "BLOCK", {"reasons": ["4111111111111111"]})
    trail.append(TENANT, "BLOCK", {"content_hash": "4111111111111111"})  # hash field: exempt


def test_nit_cancelled_run_is_closed_and_audited(tmp_path: Path) -> None:
    h = Harness(
        tmp_path,
        [ticket("t_c", "Cannot connect", SRV)],
        llm=rule_based(),
        faults=["write_timeout_before_commit"],
    )

    async def cancelled(_wait: float) -> None:
        raise asyncio.CancelledError  # cancelled while reconciling

    h.runner.sleep = cancelled
    with pytest.raises(asyncio.CancelledError):
        h.run("t_c", "ev1")
    runs = h.rows("SELECT fsm_state, error_code, finished_at FROM workflow_runs")
    assert runs[-1]["fsm_state"] == "DONE" and runs[-1]["error_code"] == "CANCELLED"
    assert runs[-1]["finished_at"]
    assert AuditTrailWriter(h.db).verify_chain(h.auth.tenant_id).entries == 1


def test_nit_ambiguous_chain_step_is_queued_once(tmp_path: Path) -> None:
    r = rig(tmp_path)
    steps = [step(Remote(), 0), step(Remote(fail_with=timeout()), 1)]
    result = run(r.ledger.execute_steps(steps, r.reconciler()))
    assert result.status == "PARTIAL_FAILURE" and r.status(1) == "AMBIGUOUS"
    assert [q.reason for q in r.queue.requests] == ["AMBIGUOUS_WRITE_OUTCOME"]
