"""T-12 review round 6: regression tests (each failed on bb88735)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from core_testkit import REF, Harness, rule_based, ticket

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
M2 = "Update: the SRV lookup also fails from a second machine on another network."


def _new_message(h: Harness, ticket_id: str) -> None:
    h.adapter._ticket(ticket_id).entries.append(  # noqa: SLF001 - test-only timeline
        {
            "entry_id": f"{ticket_id}_m2",
            "kind": "client",
            "channel": "email",
            "author_ref": "contact_a",
            "body": M2,
            "created_at": REF + timedelta(hours=1),
        }
    )


def test_r6_1_replayed_event_after_a_new_message_answers_it(tmp_path: Path) -> None:
    """P13: ev1 answers e0; m2 arrives; ev1 is redelivered -> m2 gets its own note."""
    h = Harness(tmp_path, [ticket("t_p", "Cannot connect to the cluster", SRV)], llm=rule_based())
    assert h.run("t_p", "ev1").outcome == "SUCCEEDED" and h.adapter.post_calls == 1
    _new_message(h, "t_p")
    replay = h.run("t_p", "ev1")
    assert h.adapter.post_calls == 2 and not replay.already_existed  # m2 is answered
    again = h.run("t_p", "ev2")
    assert h.adapter.post_calls == 2 and again.already_existed  # one note per message
    marks = [e.correlation_id for e in h.bundle("t_p").entries if e.is_agent_action]
    assert len(marks) == len(set(marks)) == 2


def test_r6_1_note_correlation_id_is_stable_per_message(tmp_path: Path) -> None:
    """AC-06-03 still holds: two events for the same message use the same note anchor."""
    h = Harness(tmp_path, [ticket("t_s", "Cannot connect to the cluster", SRV)], llm=rule_based())
    first, second = h.run("t_s", "ev1"), h.run("t_s", "ev2")
    assert first.correlation_id == second.correlation_id and h.adapter.post_calls == 1
