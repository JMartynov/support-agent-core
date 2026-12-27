"""Adapter API 1.5: an adapter says that it could not read a whole ticket (adapter-osticket #28)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from saf_adapter_sdk import CanonicalTicketBundle, trim_bundle
from saf_adapter_sdk.conformance import CheckResult, ConformanceTarget, run_check
from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_knowledge, sample_tickets


class _ReadsAPart(FakeAdapter):
    """``said``: what it reports about the large ticket, of which it read only a part."""

    def __init__(self, **said: Any) -> None:
        super().__init__(tickets=sample_tickets(), knowledge=sample_knowledge())
        self.said = said

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        bundle = await super().get_ticket_bundle(ticket_id)
        if ticket_id != "t_large":
            return bundle
        return trim_bundle((bundle.untrimmed or bundle).model_copy(update=self.said))


def _large(adapter: FakeAdapter) -> CanonicalTicketBundle:
    return asyncio.run(adapter.get_ticket_bundle("t_large"))


def _check(adapter: FakeAdapter, **more: Any) -> CheckResult:
    target = ConformanceTarget(factory=lambda _: adapter, config={}, ticket_id="t1", **more)
    return asyncio.run(run_check("CONF-05", target))


def test_the_mark_is_in_the_short_and_in_the_whole_ticket() -> None:
    short = _large(_ReadsAPart(is_source_incomplete=True))
    assert short.untrimmed is not None
    assert short.is_source_incomplete and short.untrimmed.is_source_incomplete
    assert not _large(_ReadsAPart()).is_source_incomplete


@pytest.mark.parametrize("name", ["large_ticket_id", "incomplete_ticket_id"])
def test_missing_text_must_be_reported(name: str) -> None:
    silent = _check(_ReadsAPart(older_entries_omitted=5), **{name: "t_large"})
    assert silent.status == "failed" and "is_source_incomplete" in silent.detail
    honest = _ReadsAPart(older_entries_omitted=5, is_source_incomplete=True)
    assert _check(honest, **{name: "t_large"}).status == "passed"


def test_a_complete_ticket_needs_no_mark() -> None:
    assert _check(_ReadsAPart(), large_ticket_id="t_large").status == "passed"


@pytest.mark.parametrize("ticket_id", ["t1", "t_large"])
def test_a_mark_in_only_one_of_the_two_copies_fails(ticket_id: str) -> None:
    class MarksTooLate(FakeAdapter):
        async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
            whole = (await super().get_ticket_bundle(ticket_id)).untrimmed
            bundle = await super().get_ticket_bundle(ticket_id)
            marked = bundle.model_copy(update={"is_source_incomplete": True})
            return marked.model_copy(update={"untrimmed": whole or bundle})

    adapter = MarksTooLate(tickets=sample_tickets(), knowledge=sample_knowledge())
    target = ConformanceTarget(factory=lambda _: adapter, config={}, ticket_id=ticket_id)
    result = asyncio.run(run_check("CONF-05", target))
    assert result.status == "failed" and "only one" in result.detail


def test_a_pass_says_when_no_incomplete_ticket_was_checked() -> None:
    """Otherwise a connector that hides its reading limit looks proven (review of #169)."""
    assert "incomplete_ticket_id" in _check(_ReadsAPart()).detail
    honest = _ReadsAPart(is_source_incomplete=True)
    assert _check(honest, incomplete_ticket_id="t_large").detail == ""
