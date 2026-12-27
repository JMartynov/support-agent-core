"""H07-TC-01 … 03: the optional customer-reply port and its conformance checks."""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from saf_adapter_sdk import (
    AdapterCapabilities,
    CanonicalTicketBundle,
    CustomerReplyAdapter,
    ReplyContext,
    ReplyRef,
    ReplyRequest,
    StillAllowed,
    WriteTimeoutUnknownOutcome,
    reply_match_hash,
)
from saf_adapter_sdk.conformance import ConformanceTarget, run_check, run_conformance
from saf_adapter_sdk.fake_adapter import FakeAdapter, create_fake_adapter
from saf_adapter_sdk.fake_replies import FakeReplyAdapter, create_fake_reply_adapter

REPLY_CHECKS = ("CONF-16", "CONF-17", "CONF-18")


def _target(factory: Any = create_fake_reply_adapter, **extra: Any) -> ConformanceTarget:
    values: dict[str, Any] = {
        "ticket_id": "t1",
        "reply_ticket_id": "t1",
        "large_ticket_id": "t_large",
        "fault_config": lambda f: {"fault_injection": [f]},
        **extra,
    }
    return ConformanceTarget(factory=factory, config={}, **values)


@pytest.mark.parametrize("check_id", REPLY_CHECKS)
@pytest.mark.parametrize("factory", [create_fake_adapter, create_fake_reply_adapter])
def test_h07_tc_01_checks_pass_with_and_without_the_capability(factory: Any, check_id: str) -> None:
    result = asyncio.run(run_check(check_id, _target(factory)))
    assert result.status == "passed", result.detail


def test_h07_tc_01_reply_adapter_passes_the_whole_suite() -> None:
    report = asyncio.run(run_conformance(_target(), strict=False))
    assert report.skipped == ["CONF-01", "CONF-20"]
    assert report.compliant, [r for r in report.results if r.status == "failed"]


def test_h07_tc_01_capability_without_a_thread_ticket_is_not_compliant() -> None:
    for check_id in REPLY_CHECKS:
        result = asyncio.run(run_check(check_id, _target(reply_ticket_id=None)))
        assert result.status == "failed" and "not applicable" in result.detail


def test_h07_tc_02_default_adapter_has_neither_capability_nor_methods() -> None:
    caps = asyncio.run(FakeAdapter().get_capabilities())
    assert caps.supports_customer_replies is False
    assert not isinstance(FakeAdapter(), CustomerReplyAdapter)
    assert isinstance(FakeReplyAdapter(), CustomerReplyAdapter)


class _ClaimsOnly(FakeAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_customer_replies": True})


class _Unannounced(FakeReplyAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_customer_replies": False})


class _Marker(FakeReplyAdapter):
    async def send_customer_reply(
        self, request: ReplyRequest, still_allowed: StillAllowed | None = None
    ) -> ReplyRef:
        marked = request.model_copy(update={"text": f"{request.text} [ref:{'x' * 8}]"})
        return await super().send_customer_reply(marked, still_allowed)


class _NeverAsks(FakeReplyAdapter):
    async def send_customer_reply(
        self, request: ReplyRequest, still_allowed: StillAllowed | None = None
    ) -> ReplyRef:
        return await super().send_customer_reply(request)


class _Retries(FakeReplyAdapter):
    async def send_customer_reply(
        self, request: ReplyRequest, still_allowed: StillAllowed | None = None
    ) -> ReplyRef:
        try:
            return await super().send_customer_reply(request, still_allowed)
        except WriteTimeoutUnknownOutcome:
            self._append(self._ticket(request.ticket_id), "staff", request.text)
            raise


class _OtherNoteIds(FakeReplyAdapter):
    """Lists a note as ``note:<id>``, but its write answers ``<id>``."""

    async def get_reply_context(
        self, ticket_id: str, own_notes: Collection[str] = ()
    ) -> ReplyContext:
        context = await super().get_reply_context(ticket_id, own_notes)
        entries = [
            e.model_copy(update={"entry_id": f"note:{e.entry_id}"})
            if e.kind == "internal_note"
            else e
            for e in context.entries
        ]
        return context.model_copy(update={"entries": entries})


class _HidesTheNumber(FakeReplyAdapter):
    """The ticket has a number, and the approver would see only its id (core #117)."""

    async def get_ticket_bundle(self, *args: Any, **values: Any) -> CanonicalTicketBundle:
        bundle = await super().get_ticket_bundle(*args, **values)
        return bundle.model_copy(update={"number": "482913"})


@pytest.mark.parametrize(
    ("adapter", "check_id", "detail"),
    [
        (_HidesTheNumber, "CONF-16", "another ticket number"),
        (_OtherNoteIds, "CONF-16", "another entry_id"),
        (_ClaimsOnly, "CONF-16", "without its methods"),
        (_Unannounced, "CONF-16", "without the capability"),
        (_Marker, "CONF-17", "reply not found"),
        (_NeverAsks, "CONF-17", "still_allowed was not asked"),
        (_Retries, "CONF-18", "retried the reply"),
    ],
)
def test_h07_tc_03_broken_adapters_are_found(adapter: Any, check_id: str, detail: str) -> None:
    def factory(config: Mapping[str, Any]) -> Any:
        from saf_adapter_sdk.fake_adapter import sample_tickets

        return adapter(tickets=sample_tickets(), fault_injection=config.get("fault_injection", ()))

    result = asyncio.run(run_check(check_id, _target(factory)))
    assert result.status == "failed" and detail in result.detail


def test_h07_tc_03_match_hash_ignores_wrapping_only() -> None:
    assert reply_match_hash("a  b\r\nc") == reply_match_hash("a b c")
    assert reply_match_hash("a b c") != reply_match_hash("a b C")
    request = ReplyRequest(
        not_after=datetime.now(UTC) + timedelta(minutes=2),
        ticket_id="t",
        thread_ref="th",
        recipient_ref="r",
        text="private words",
        after_message_ref="m",
        expected_version="1",
        expected_context="c",
        correlation_id="x",
    )
    assert "private words" not in repr(request)
