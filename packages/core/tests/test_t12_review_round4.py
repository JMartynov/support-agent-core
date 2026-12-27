"""T-12 review round 4: regression tests (each failed on ee4a1ec)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

from core_testkit import REF, Harness, rule_based, ticket
from saf_core.reliability import LedgerStatus, WriteReconciler
from t12_testkit import key as step_key
from t12_testkit import rig, run

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
REPLY = "Update: the SRV lookup also fails from a second machine on another network."


def test_r4_1_reply_that_lands_while_the_bot_works_is_answered(tmp_path: Path) -> None:
    """Timeline [e0, R, N]: R arrived before the bot's note N was posted."""
    h = Harness(tmp_path, [ticket("t_r", "Cannot connect to the cluster", SRV)], llm=rule_based())
    original = h.adapter.add_internal_note
    late = {"done": False}

    async def reply_first(*args: Any, **kwargs: Any) -> Any:
        if not late["done"]:  # the customer replies between the bot's read and its POST
            late["done"] = True
            h.adapter._ticket("t_r").entries.append(  # noqa: SLF001 - test-only timeline
                {
                    "entry_id": "t_r_e1",
                    "kind": "client",
                    "channel": "email",
                    "author_ref": "contact_a",
                    "body": REPLY,
                    "created_at": REF + timedelta(minutes=1),
                }
            )
        return await original(*args, **kwargs)

    h.adapter.add_internal_note = reply_first  # type: ignore[method-assign]
    assert h.run("t_r", "ev1").outcome == "SUCCEEDED" and h.adapter.post_calls == 1
    assert [e.entry_id for e in h.bundle("t_r").entries][-2] == "t_r_e1"  # [e0, R, N]
    second = h.run("t_r", "ev2")
    assert second.outcome == "SUCCEEDED" and h.adapter.post_calls == 2  # R is answered
    third = h.run("t_r", "ev3")
    assert third.already_existed and h.adapter.post_calls == 2  # no further POST


def test_nit_window_expiry_queues_only_when_this_call_made_the_row_ambiguous(
    tmp_path: Path,
) -> None:
    r = rig(tmp_path)
    k = step_key()
    r.ledger.acquire(k, "h", "saf-corr-0")
    r.ledger.start_reconciling(k, 60)
    other = WriteReconciler(r.ledger, r.reconciler().settings)

    async def lookup(_cid: str) -> str | None:  # another worker settles the row meanwhile
        other.ledger.transition(k, LedgerStatus.AMBIGUOUS, {LedgerStatus.RECONCILING})
        return None

    result = run(r.reconciler().reconcile(k, lookup))
    assert result.status == "AMBIGUOUS"
    assert r.queue.requests == []  # the other worker's transition, not this call's
