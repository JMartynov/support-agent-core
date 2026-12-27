"""Adapter API 2.2: which timeline entry is a sent reply (core #86); CONF-28."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry
from saf_adapter_sdk.conformance import ConformanceTarget, run_check
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_adapter_sdk.fake_replies import FakeReplyAdapter, create_fake_reply_adapter

Entry = CanonicalTimelineEntry
TICKET = "t1"


def _run(adapter: Callable[[Mapping[str, Any]], Any], **extra: Any) -> tuple[str, str]:
    target = ConformanceTarget(factory=adapter, config={}, **{"ticket_id": TICKET, **extra})
    result = asyncio.run(run_check("CONF-28", target))
    return result.status, result.detail


def _with(change: Callable[[Entry], dict[str, Any]]) -> Callable[[Mapping[str, Any]], Any]:
    """The fake, but its timeline gives other values."""

    def factory(config: Mapping[str, Any]) -> FakeReplyAdapter:
        adapter = create_fake_reply_adapter(config)
        real = adapter.get_ticket_bundle

        async def changed(ticket_id: str) -> CanonicalTicketBundle:
            bundle = await real(ticket_id)
            entries = [e.model_copy(update=change(e)) for e in bundle.entries]
            return bundle.model_copy(update={"entries": entries})

        adapter.get_ticket_bundle = changed  # type: ignore[method-assign]
        return adapter

    return factory


def _is_reply(entry: Entry) -> bool:
    return entry.body.startswith("Conformance reply")


def test_an_entry_without_the_reference_stays_valid() -> None:
    entry = {"entry_id": "e", "kind": "client", "body": "x", "created_at": "2026-01-01T00:00:00Z"}
    assert Entry.model_validate(entry).message_ref is None


def test_the_fake_marks_its_replies() -> None:
    assert _run(create_fake_reply_adapter, reply_ticket_id=TICKET) == ("passed", "")


def test_an_adapter_that_offers_nothing_passes() -> None:
    assert _run(lambda _config: FakeAdapter())[0] == "passed"
    silent = _with(lambda _entry: {"message_ref": None})
    assert _run(silent, reply_ticket_id=TICKET)[0] == "passed"


@pytest.mark.parametrize(
    "change",
    [
        lambda e: {"message_ref": None if _is_reply(e) else e.entry_id},  # one copy lost it
        lambda e: {"message_ref": f"other-{e.entry_id}"},  # not what ReplyRef says
        lambda e: {"message_ref": e.entry_id, "kind": "client"},
    ],
)
def test_a_sent_reply_that_cannot_be_recognised_is_found(change: Any) -> None:
    status, detail = _run(_with(change), reply_ticket_id=TICKET)
    assert status == "failed" and "message_ref" in detail


def test_two_entries_with_one_reference_are_found(monkeypatch: pytest.MonkeyPatch) -> None:
    real = FakeReplyAdapter.get_ticket_bundle

    async def twice(self: FakeReplyAdapter, ticket_id: str) -> CanonicalTicketBundle:
        bundle = await real(self, ticket_id)
        return bundle.model_copy(update={"entries": [*bundle.entries, bundle.entries[-1]]})

    monkeypatch.setattr(FakeReplyAdapter, "get_ticket_bundle", twice)
    status, detail = _run(create_fake_reply_adapter, reply_ticket_id=TICKET)
    assert status == "failed" and "exactly one" in detail


def test_without_a_ticket_for_replies_the_check_does_not_apply() -> None:
    assert _run(create_fake_reply_adapter)[0] == "failed"  # strict: skipped counts as failed
