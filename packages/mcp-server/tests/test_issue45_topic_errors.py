"""Issue #45: a rejected ``triage.topic`` tells the model which values are accepted.

Contract (T-10 section 13, [proposed]): the topic of a triage section must be a configured label;
``null``, ``""`` and a missing topic are rejected like an unknown label. ``next_step`` lists the
ordinary topics first (at most ``TOPIC_LIST_LIMIT``) and the stop topics separately, in full, as
"always go to a human". With no ordinary topic (a default ``PolicyFile``: only the default stop
topics) omitting triage leads. Without a draft or handoff card, omitting triage alone is a dead end,
so the step says to put the summary in one. Values are never echoed; ``errors`` holds field names.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, Harness
from saf_core.config import CoreSettings, PolicyFile
from saf_mcp_server.proposal_help import (
    EMPTY_PROPOSAL_STEP,
    HANDOFF_REQUIRED,
    NEEDS_PART,
    STOP_TOPICS_NOTE,
    TOPIC_LIST_LIMIT,
)
from saf_mcp_server.tools_write import NEXT_STEP

TOOL = "write_note:draft"
DRAFT = {
    "text": "Please check the DNS SRV record, see kb_dns_srv_01.",
    "cited_kb_ids": ["kb_dns_srv_01"],
}
STOP = "access_reset, billing_refund, gdpr_delete, licensing_transfer"
ORDINARY = "app_memory, connectivity_dns, data_export, general"


def _core(**policy: Any) -> CoreSettings:
    """A policy built like a config without policy files (defaults) plus ``policy``."""
    return CoreSettings(policy=PolicyFile.model_validate(policy))


def _propose(h: Harness, proposal: dict[str, Any]) -> dict[str, Any]:
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t_clean"})
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"})  # grounds the KB id
    args = {
        "ticket_id": "t_clean",
        "content": proposal,
        "correlation_id": bundle["correlation_id"],
    }
    return h.ok(TOOL, args)


def _rejected_topic(out: dict[str, Any], h: Harness) -> str:
    assert out["status"] == "REJECTED" and out["reasons"] == ["invalid_proposal_schema"]
    assert out["errors"] == ["triage.topic"] and h.adapter.post_calls == 0
    return str(out["next_step"])


def test_configured_label_is_accepted(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    out = _propose(h, {"triage": {"topic": "connectivity_dns"}, "draft": DRAFT})
    assert out["status"] == "WRITTEN" and out["errors"] == []


@pytest.mark.parametrize("topic", ["FAKE_not_a_topic", "", None])
def test_invalid_topic_lists_ordinary_then_stop_topics(tmp_path: Path, topic: str | None) -> None:
    h = Harness(tmp_path, [CLEAN])
    step = _rejected_topic(_propose(h, {"triage": {"topic": topic}, "draft": DRAFT}), h)
    assert step == (
        f"triage.topic must be one of: {ORDINARY}. Stop topics ({STOP_TOPICS_NOTE}): {STOP}."
        " Or omit the triage section."
    )
    assert NEXT_STEP["REJECTED"] not in step and "FAKE_not_a_topic" not in step


def test_missing_topic_lists_the_configured_labels(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    out = _propose(h, {"triage": {"summary": "SRV lookup fails."}, "draft": DRAFT})
    assert _rejected_topic(out, h).startswith(f"triage.topic must be one of: {ORDINARY}.")


@pytest.mark.parametrize("proposal", [{"draft": DRAFT}, {"triage": None, "draft": DRAFT}])
def test_omitted_triage_is_accepted(tmp_path: Path, proposal: dict[str, Any]) -> None:
    out = _propose(Harness(tmp_path, [CLEAN]), proposal)
    assert out["status"] == "WRITTEN" and out["errors"] == []


@pytest.mark.parametrize("topic", ["general", "", None])
def test_default_policy_leads_with_omitting_triage(tmp_path: Path, topic: str | None) -> None:
    """Issue #45's own setup: no policy files, so only the four default stop topics exist."""
    h = Harness(tmp_path, [CLEAN], core=_core())
    assert h.backend.settings.allowed_topics == tuple(STOP.split(", "))
    step = _rejected_topic(_propose(h, {"triage": {"topic": topic}, "draft": DRAFT}), h)
    assert step == (
        "No ordinary triage topics are configured: omit the triage section."
        f" Stop topics ({STOP_TOPICS_NOTE}): {STOP}."
    )


def test_no_topics_at_all_says_omit_triage(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], core=_core(stop_topics_high=[]))
    step = _rejected_topic(_propose(h, {"triage": {"topic": None}, "draft": DRAFT}), h)
    assert step == "No ordinary triage topics are configured: omit the triage section."


HANDOFF_ADVICE = (
    " and put the summary in a handoff card (symptom and question_for_l2 are required);"
    " use a draft only for a real customer reply"
)


def test_handoff_advice_matches_the_handoff_schema() -> None:
    """The advice is built from the model; this pins the wording against schema drift."""
    assert HANDOFF_REQUIRED == ("symptom", "question_for_l2") and NEEDS_PART == HANDOFF_ADVICE


def test_triage_only_proposal_is_told_to_use_a_handoff_card(tmp_path: Path) -> None:
    """The ticket-triage skill sends triage only; omitting it then must not be a dead end."""
    h = Harness(tmp_path, [CLEAN], core=_core())
    out = _propose(h, {"triage": {"topic": "general", "summary": "SRV lookup fails."}})
    step = _rejected_topic(out, h)
    assert step.startswith(
        "No ordinary triage topics are configured: omit the triage section" + HANDOFF_ADVICE + "."
    )
    follow_up = _propose(h, {})
    assert follow_up["status"] == "REJECTED" and follow_up["reasons"] == ["empty_proposal"]
    assert follow_up["next_step"] == (
        "A proposal needs at least one part: triage (with a configured topic), a draft or a handoff"
        " card. If no topic fits," + HANDOFF_ADVICE.removeprefix(" and") + "."
    )
    assert follow_up["next_step"] == EMPTY_PROPOSAL_STEP and h.adapter.post_calls == 0


def test_handoff_written_as_the_message_says_is_recorded(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], core=_core())
    card = {"symptom": "SRV lookup fails.", "question_for_l2": "Is the DNS SRV record valid?"}
    out = _propose(h, {"handoff": card})
    assert out["status"] == "WRITTEN" and out["errors"] == [] and h.adapter.post_calls == 1
    assert "Handoff card for L2:" in h.notes("t_clean")[0]


def test_triage_only_with_ordinary_topics_mentions_the_handoff(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    step = _rejected_topic(_propose(h, {"triage": {"topic": None}, "handoff": None}), h)
    assert step.endswith("Or omit the triage section" + HANDOFF_ADVICE + ".")


def test_topic_and_other_errors_add_the_generic_sentence(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    bad_card = {"symptom": "x", "question_for_l2": "y", "facts": "not a list", "ruled_out": 1}
    out = _propose(h, {"triage": {"topic": None}, "handoff": bad_card})
    assert out["errors"] == ["handoff.facts", "handoff.ruled_out", "triage.topic"]
    step = str(out["next_step"])
    assert step.startswith("triage.topic must be one of: ")
    assert step.endswith("Or omit the triage section. " + NEXT_STEP["REJECTED"])


def test_default_policy_proposal_without_triage_is_recorded(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], core=_core())
    out = _propose(h, {"draft": DRAFT})
    assert out["status"] == "WRITTEN" and out["errors"] == [] and h.adapter.post_calls == 1


def _numbered(count: int) -> dict[str, Any]:
    return {f"topic_{n:02d}": {"risk": "LOW"} for n in range(count)}


def test_long_topic_list_is_bounded_but_stop_topics_stay(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], core=_core(topics=_numbered(TOPIC_LIST_LIMIT + 5)))
    step = _rejected_topic(_propose(h, {"triage": {"topic": "nope"}, "draft": DRAFT}), h)
    shown = ", ".join(f"topic_{n:02d}" for n in range(TOPIC_LIST_LIMIT))
    assert step.startswith(f"triage.topic must be one of: {shown} (+5 more). Stop topics (")
    assert f"topic_{TOPIC_LIST_LIMIT:02d}" not in step and STOP in step


def test_topic_list_at_the_limit_has_no_more_marker(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], core=_core(topics=_numbered(TOPIC_LIST_LIMIT)))
    step = _rejected_topic(_propose(h, {"triage": {"topic": "nope"}, "draft": DRAFT}), h)
    assert "more)" not in step and f"topic_{TOPIC_LIST_LIMIT - 1:02d}. Stop topics" in step


def test_other_schema_errors_keep_the_generic_next_step(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    out = _propose(h, {"triage": {"topic": "connectivity_dns"}, "confidence": 0.99})
    assert out["status"] == "REJECTED" and out["errors"] == ["(unknown field)"]
    assert out["next_step"] == NEXT_STEP["REJECTED"]


def test_stop_topic_also_in_topics_is_listed_only_as_stop_topic(tmp_path: Path) -> None:
    topics = {"general": {"risk": "LOW"}, "billing_refund": {"risk": "HIGH"}}
    h = Harness(tmp_path, [CLEAN], core=_core(topics=topics))
    step = _rejected_topic(_propose(h, {"triage": {"topic": "nope"}, "draft": DRAFT}), h)
    assert step.startswith(
        f"triage.topic must be one of: general. Stop topics ({STOP_TOPICS_NOTE}): {STOP}."
    )


def test_handoff_card_counts_as_another_part(tmp_path: Path) -> None:
    handoff = {"symptom": "Cannot connect.", "question_for_l2": "Is the cluster reachable?"}
    h = Harness(tmp_path, [CLEAN])
    step = _rejected_topic(_propose(h, {"triage": {"topic": None}, "handoff": handoff}), h)
    assert step.endswith("Or omit the triage section.") and NEEDS_PART not in step


def test_a_twenty_label_policy_is_listed_in_full(tmp_path: Path) -> None:
    """A real policy with 20 labels must not be cut off."""
    h = Harness(tmp_path, [CLEAN], core=_core(topics=_numbered(20)))
    step = _rejected_topic(_propose(h, {"triage": {"topic": "nope"}, "draft": DRAFT}), h)
    assert "more)" not in step and "topic_19. Stop topics" in step
