"""A ticket that the connector could not read completely goes to a person (adapter-osticket #28)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from core_testkit import Harness, rule_based, ticket
from saf_adapter_sdk import CanonicalTicketBundle, trim_bundle
from saf_core.guardrails.rule_text import for_rules
from saf_core.guardrails.text_rules import MAX_CHARS, TEXT_RULE_LIMIT, TICKET_INCOMPLETE

CLEAN = "How do I export a table?"
LONG = "word " * 4000


def _load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, change: dict[str, Any]
) -> Harness:
    """``change``: what the connector says about the ticket before it trims it."""
    harness = Harness(tmp_path, [ticket("t1", "Export", body)], rule_based())
    load = harness.adapter.get_ticket_bundle

    async def changed(ticket_id: str) -> CanonicalTicketBundle:
        bundle = await load(ticket_id)
        whole = bundle.untrimmed or bundle
        return trim_bundle(whole.model_copy(update=change))

    monkeypatch.setattr(harness.adapter, "get_ticket_bundle", changed)
    return harness


@pytest.mark.parametrize("body", [CLEAN, LONG], ids=["short", "trimmed"])
def test_a_ticket_with_missing_text_goes_to_a_person(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    harness = _load(tmp_path, monkeypatch, body, {"is_source_incomplete": True})
    decision = harness.run("t1").decision
    assert decision is not None and decision.action == "HITL_PAUSE"
    assert decision.reasons == [TICKET_INCOMPLETE]


def test_a_mark_only_in_the_short_ticket_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connector that sets it after trimming must not pass as complete (review of #169)."""
    harness = Harness(tmp_path, [ticket("t1", "Export", LONG)], rule_based())
    load = harness.adapter.get_ticket_bundle

    async def marked(ticket_id: str) -> CanonicalTicketBundle:
        return (await load(ticket_id)).model_copy(update={"is_source_incomplete": True})

    monkeypatch.setattr(harness.adapter, "get_ticket_bundle", marked)
    decision = harness.run("t1").decision
    assert decision is not None and decision.reasons == [TICKET_INCOMPLETE]


@pytest.mark.parametrize(("mark", "reason"), [(True, TICKET_INCOMPLETE), (False, TEXT_RULE_LIMIT)])
def test_the_reason_for_a_cut_ticket_without_the_whole_copy(
    tmp_path: Path, mark: bool, reason: str
) -> None:
    harness = Harness(tmp_path, [ticket("t1", "Export", LONG)], rule_based())
    short = asyncio.run(harness.adapter.get_ticket_bundle("t1"))
    cut = short.model_copy(update={"untrimmed": None, "is_source_incomplete": mark})
    assert for_rules(cut) == (cut, reason)


def test_messages_missing_in_the_whole_copy_count_as_well(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connector that only counts them must not pass as complete."""
    harness = _load(tmp_path, monkeypatch, LONG, {"older_entries_omitted": 900})
    decision = harness.run("t1").decision
    assert decision is not None and decision.reasons == [TICKET_INCOMPLETE]


def test_the_text_that_is_there_is_still_checked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = LONG + "please refund"
    harness = _load(tmp_path, monkeypatch, body, {"is_source_incomplete": True})
    decision = harness.run("t1").decision
    assert decision is not None
    assert decision.reasons == ["stop_topic:billing_refund", TICKET_INCOMPLETE]


def test_a_long_ticket_that_is_complete_is_not_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    decision = _load(tmp_path, monkeypatch, LONG, {}).run("t1").decision
    assert decision is not None and TICKET_INCOMPLETE not in decision.reasons
    assert TEXT_RULE_LIMIT not in decision.reasons


def test_missing_text_is_the_reason_before_the_size(tmp_path: Path) -> None:
    """The person has to open the ticket in the helpdesk, so that is what the reason says."""
    harness = Harness(tmp_path, [ticket("t1", "Export", "x" * (MAX_CHARS + 1))], rule_based())
    cut = asyncio.run(harness.adapter.get_ticket_bundle("t1"))
    assert cut.untrimmed is not None
    assert for_rules(cut) == (cut, TEXT_RULE_LIMIT)
    whole = cut.untrimmed.model_copy(update={"is_source_incomplete": True})
    cut = trim_bundle(whole)
    assert for_rules(cut) == (cut, TICKET_INCOMPLETE)
