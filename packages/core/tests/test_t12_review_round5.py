"""Regression tests."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

from core_testkit import REF, Harness, rule_based, run_sync, ticket
from t12_testkit import Queue

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
FILLER = " Update: the SRV lookup also fails from a second machine on another network."


def _late_reply(h: Harness, ticket_id: str, chars: int) -> None:
    original = h.adapter.add_internal_note
    late = {"done": False}

    async def reply_first(*args: Any, **kwargs: Any) -> Any:
        if not late["done"]:  # the customer replies between the bot's read and its POST
            late["done"] = True
            h.adapter._ticket(ticket_id).entries.append(  # noqa: SLF001 - test-only timeline
                {
                    "entry_id": f"{ticket_id}_e1",
                    "kind": "client",
                    "channel": "email",
                    "author_ref": "contact_a",
                    "body": (SRV + FILLER * (chars // len(FILLER) + 1))[:chars],
                    "created_at": REF + timedelta(minutes=1),
                }
            )
        return await original(*args, **kwargs)

    h.adapter.add_internal_note = reply_first  # type: ignore[method-assign]


def test_r5_1_large_late_reply_is_answered(tmp_path: Path) -> None:
    """P6 with R = 8,000 chars: [e0, R, N] used to trim to [N] and be SKIPPED forever."""
    h = Harness(tmp_path, [ticket("t_r", "Cannot connect to the cluster", SRV)], llm=rule_based())
    _late_reply(h, "t_r", 8000)
    assert h.run("t_r", "ev1").outcome == "SUCCEEDED" and h.adapter.post_calls == 1
    second = h.run("t_r", "ev2")
    assert h.adapter.post_calls == 2 and second.outcome == "SUCCEEDED"  # R is answered
    third = h.run("t_r", "ev3")
    assert h.adapter.post_calls == 2 and third.already_existed  # no further POST


def test_r5_1b_omitted_entries_without_a_customer_entry_go_to_a_human(tmp_path: Path) -> None:
    """Defence in the runner: nothing to answer in the bundle, but entries were omitted, so
    the answer cannot be verified -> a human is asked (not a silent ALREADY_ANSWERED)."""
    raw = ticket("t_o", "Cannot connect to the cluster: querySrv ENOTFOUND", SRV)
    raw["entries"] = [
        {
            "entry_id": "t_o_n1",
            "kind": "internal_note",
            "channel": "api",
            "author_ref": "bot_fake",
            "body": "Earlier agent note.",
            "created_at": REF,
            "is_agent_action": True,
        }
    ]
    raw["older_entries_omitted"] = 2  # an adapter-side cap dropped the customer messages
    h = Harness(tmp_path, [raw], llm=rule_based())
    h.runner.human_queue = queue = Queue()
    out = h.run("t_o", "ev1")
    assert h.adapter.post_calls == 0 and out.outcome == "SKIPPED"
    assert [q.reason for q in queue.requests] == ["ANSWER_UNVERIFIED"]
    assert "human_review_required" in out.flags
    # a further note of ours, such as the one that tells a person, is the same question
    run_sync(h.adapter.add_internal_note("t_o", "A person is needed.", "saf-other", None))
    h.run("t_o", "ev2")
    assert len({q.key for q in queue.requests}) == 1 and len(queue.requests) == 2
