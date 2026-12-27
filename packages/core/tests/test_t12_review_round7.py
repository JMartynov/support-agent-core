"""T-12 review round 7: regression tests (failed on d5280dc unless marked as a guard)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import REF, Harness, rule_based, ticket
from saf_core.reliability import AuditTrailWriter, AuditZeroPIIViolationError
from t12_testkit import TENANT, make_db

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
FILLER = " Update: the SRV lookup also fails from a second machine on another network."


def _entry(entry_id: str, kind: str, body: str, hours: int) -> dict[str, Any]:
    return {
        "entry_id": entry_id,
        "kind": kind,
        "channel": "email" if kind == "client" else "other",
        "author_ref": "contact_a" if kind == "client" else "staff_1",
        "body": body,
        "created_at": REF + timedelta(hours=hours),
    }


def _append(h: Harness, ticket_id: str, entry: dict[str, Any]) -> None:
    h.adapter._ticket(ticket_id).entries.append(entry)  # noqa: SLF001 - test-only timeline


# ------------------------------------------------------------------ R7-1
def test_r7_1_staff_internal_note_is_not_the_message_to_answer(tmp_path: Path) -> None:
    """P14: [e0, N, R (8.7k chars), H (staff internal note)] -> R is kept and answered."""
    h = Harness(tmp_path, [ticket("t_h", "Cannot connect to the cluster", SRV)], llm=rule_based())
    assert h.run("t_h", "ev1").outcome == "SUCCEEDED" and h.adapter.post_calls == 1
    reply = (SRV + FILLER * 120)[:8700]
    _append(h, "t_h", _entry("t_h_r", "client", reply, 1))
    _append(h, "t_h", _entry("t_h_h", "internal_note", "Checked the status page: green.", 2))
    assert "t_h_r" in [e.entry_id for e in h.bundle("t_h").entries]  # trimming keeps R
    h.run("t_h", "ev2")
    assert h.adapter.post_calls == 2  # R is answered
    assert h.run("t_h", "ev3").already_existed and h.adapter.post_calls == 2


def test_r7_1_staff_note_after_the_bot_note_gives_no_second_note(tmp_path: Path) -> None:
    """P4: [e0, N, H] -> e0 is still the answered message: cached, no POST."""
    h = Harness(tmp_path, [ticket("t_p4", "Cannot connect to the cluster", SRV)], llm=rule_based())
    assert h.run("t_p4", "ev1").outcome == "SUCCEEDED"
    _append(h, "t_p4", _entry("t_p4_h", "internal_note", "Asked for the URI.", 1))
    assert h.run("t_p4", "ev2").already_existed and h.adapter.post_calls == 1


# ------------------------------------------------------------------ R7-2
def test_r7_2_ticket_without_entries_is_answered_once(tmp_path: Path) -> None:
    """P15: no entries (empty description) and nothing omitted -> ticket-level anchor."""
    raw = ticket("t_e", "Cannot connect to the cluster: querySrv ENOTFOUND", SRV)
    raw["entries"] = []
    h = Harness(tmp_path, [raw], llm=rule_based())
    first = h.run("t_e", "ev1")
    assert first.outcome == "SUCCEEDED" and h.adapter.post_calls == 1
    assert h.run("t_e", "ev2").already_existed and h.adapter.post_calls == 1


# ------------------------------------------------------------------ R7-3
@pytest.mark.parametrize(
    "fields",
    [
        {"flags": ["pk_partner_account"]},
        {"topic": "sk_enterprise_tier"},
        {"reasons": ["pat_safety_review"]},
    ],
)
def test_r7_3_labels_that_look_like_token_prefixes_pass(
    tmp_path: Path, fields: dict[str, Any]
) -> None:
    AuditTrailWriter(make_db(tmp_path)).append(TENANT, "AUTO_INTERNAL_NOTE", fields)


def test_r7_3_real_looking_token_is_still_refused(tmp_path: Path) -> None:
    """Guard: a prefixed token with digits is refused, in a free field and in a label field."""
    token = "ghp" + "_" + "FAKE" + "0123456789abcdefABCDEF0123456789"  # built at run time
    trail = AuditTrailWriter(make_db(tmp_path))
    for fields in ({"model_id": token}, {"flags": [token]}):
        with pytest.raises(AuditZeroPIIViolationError):
            trail.append(TENANT, "BLOCK", fields)


def test_r7_3_label_field_with_free_text_is_refused(tmp_path: Path) -> None:
    with pytest.raises(AuditZeroPIIViolationError):
        AuditTrailWriter(make_db(tmp_path)).append(TENANT, "BLOCK", {"topic": "call me back"})
