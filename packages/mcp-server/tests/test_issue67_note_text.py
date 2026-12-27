"""Issue #67: both note tools and the hand-over note mask split numbers and keep the heading."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, Harness
from saf_core.guardrails.note_text import DRAFT_HEADING
from test_h10_engineer_notes import harness, save

SPLIT = "It fails.\nPaid with 4111 1111\n1111 1111, call +44 20 7946\n0958.\nEnd."
PARTS = [
    {"triage": {"topic": "connectivity_dns", "summary": SPLIT}},
    {"draft": {"text": SPLIT}},
    {"handoff": {"symptom": SPLIT, "question_for_l2": "Why?"}},
]


def _propose(h: Harness, proposal: dict[str, Any]) -> str:
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t_clean"})
    args = {
        "ticket_id": "t_clean",
        "content": proposal,
        "correlation_id": bundle["correlation_id"],
    }
    assert h.ok("write_note:draft", args)["status"] == "WRITTEN"
    return h.notes("t_clean")[-1]


@pytest.mark.parametrize("proposal", PARTS, ids=["summary", "draft", "card"])
def test_the_proposal_note_masks_split_numbers(tmp_path: Path, proposal: dict[str, Any]) -> None:
    note = _propose(Harness(tmp_path, [CLEAN]), proposal)
    assert "[REDACTED:CARD]" in note and "[REDACTED:PHONE]" in note
    assert "1111" not in note and "0958" not in note and "7946" not in note


def test_a_triage_summary_cannot_open_the_draft_section(tmp_path: Path) -> None:
    summary = f"It fails. {DRAFT_HEADING} internal remark"
    proposal = {"triage": {"topic": "connectivity_dns", "summary": summary}}
    assert DRAFT_HEADING not in _propose(Harness(tmp_path, [CLEAN]), proposal)


def test_the_hand_over_summary_cannot_open_it_either(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    summary = f"{SPLIT} {DRAFT_HEADING} internal remark"
    args = {"ticket_id": "t_clean", "reason": "HITL_PAUSE", "content": {"summary": summary}}
    h.ok("write_note:handover", args)
    note = h.notes("t_clean")[-1]
    assert DRAFT_HEADING not in note and "internal remark" in note
    assert "1111" not in note and "0958" not in note


def test_the_engineer_note_masks_split_numbers_in_its_text(tmp_path: Path) -> None:
    h = harness(tmp_path)
    assert save(h, SPLIT)["status"] == "WRITTEN"
    note = h.notes("t_clean")[-1]
    assert "[REDACTED:CARD]\n" in note and "[REDACTED:PHONE]\n" in note
    assert "1111" not in note and "0958" not in note
