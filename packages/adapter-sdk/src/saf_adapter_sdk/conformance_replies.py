"""Conformance checks of the optional customer-reply port (H-07): CONF-16 ... CONF-18.

An adapter without ``supports_customer_replies`` passes them by not offering the methods, or by
refusing them with ``CapabilityNotSupportedError``. An adapter with it names an emulator ticket that
has a thread (``ConformanceTarget.reply_ticket_id``) and injects ``reply_timeout_after_commit``.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from .conformance_base import EMAIL_RE, Status, require, with_adapter
from .errors import CapabilityNotSupportedError, StaleContextError, WriteTimeoutUnknownOutcome
from .protocol import TicketSystemAdapter
from .replies import (
    CustomerReplyAdapter,
    ReplyContext,
    ReplyNotPossibleError,
    ReplyRequest,
)

if TYPE_CHECKING:
    from .conformance import ConformanceTarget


def reply_request(context: ReplyContext, text: str, valid_sec: float = 600) -> ReplyRequest:
    return ReplyRequest(
        ticket_id=context.ticket_id,
        thread_ref=context.thread_ref,
        recipient_ref=context.recipient_ref,
        text=text,
        after_message_ref=context.after_message_ref,
        expected_version=context.version_token,
        expected_context=context.context_token,
        correlation_id=f"conf-{uuid.uuid4().hex[:12]}",
        not_after=datetime.now(UTC) + timedelta(seconds=valid_sec),
    )


def _port(adapter: TicketSystemAdapter) -> CustomerReplyAdapter:
    require(isinstance(adapter, CustomerReplyAdapter), "reply capability without its methods")
    assert isinstance(adapter, CustomerReplyAdapter)
    return adapter


async def _supported(adapter: TicketSystemAdapter) -> bool:
    return (await adapter.get_capabilities()).supports_customer_replies


async def _refuses(adapter: TicketSystemAdapter, ticket_id: str) -> None:
    """Without the capability: no methods, or a predictable refusal."""
    if not isinstance(adapter, CustomerReplyAdapter):
        return
    try:
        await adapter.get_reply_context(ticket_id)
    except CapabilityNotSupportedError:
        return
    require(False, "reply method worked without the capability")


async def conf_16(target: ConformanceTarget) -> Status:
    """The capability matches the methods; the context is an exact DTO without addresses."""
    outcome: list[Status] = ["passed"]

    async def run(a: TicketSystemAdapter) -> None:
        if not await _supported(a):
            await _refuses(a, target.ticket_id)
            return
        port = _port(a)
        if target.reply_ticket_id is None:
            outcome[0] = "skipped"
            return
        context = await port.get_reply_context(target.reply_ticket_id)
        require(type(context) is ReplyContext, "get_reply_context type")
        refs = f"{context.thread_ref} {context.recipient_ref} {context.after_message_ref}"
        require(not EMAIL_RE.search(refs), "an e-mail address is used as a reference")
        shown = (await a.get_ticket_bundle(target.reply_ticket_id)).number
        same = (context.number or context.ticket_id) == (shown or context.ticket_id)
        require(same, "the approver would see another ticket number than read_ticket shows")
        again = await port.get_reply_context(target.reply_ticket_id)
        require(context.context_token == again.context_token, "context_token is not stable")
        note = await a.add_internal_note(
            target.reply_ticket_id, "own note", f"conf-{uuid.uuid4().hex}"
        )
        unnamed = await port.get_reply_context(target.reply_ticket_id)
        require(unnamed.context_token != context.context_token, "a note nobody named was ignored")
        noted = await port.get_reply_context(target.reply_ticket_id, [str(note.note_id)])
        require(noted.context_token == context.context_token, "own note changed context_token")
        require(noted.version_token != context.version_token, "own note did not change the version")
        # Otherwise the core takes it for a note of a person (wording check, ADR-013).
        named = [e for e in noted.entries if e.entry_id == note.note_id]
        require([e.kind for e in named] == ["internal_note"], "own note has another entry_id")

    await with_adapter(target, run)
    return outcome[0]


async def _refuses_after_the_deadline(port: CustomerReplyAdapter, context: ReplyContext) -> None:
    late = reply_request(context, f"Conformance late reply {uuid.uuid4().hex}", valid_sec=-1)
    try:
        await port.send_customer_reply(late)
    except ReplyNotPossibleError:
        require(await port.find_customer_reply(late.lookup()) is None, "a late reply was sent")
        return
    require(False, "a reply was sent after its deadline")


class _SwitchedOffError(Exception):
    pass


async def _refuses_when_no_longer_allowed(
    port: CustomerReplyAdapter, context: ReplyContext
) -> None:
    """The core's last look (API 2.1) stops the post, and its error arrives unchanged."""

    def stop() -> None:
        raise _SwitchedOffError

    request = reply_request(context, f"Conformance stopped reply {uuid.uuid4().hex}")
    try:
        await port.send_customer_reply(request, stop)
    except _SwitchedOffError:
        found = await port.find_customer_reply(request.lookup())
        require(found is None, "a reply that was no longer allowed was sent")
        return
    require(False, "still_allowed was not asked before the reply was sent")


async def conf_17(target: ConformanceTarget) -> Status:
    """One reply is stored unchanged and found again; a repeat, a stale state, a
    passed deadline or a reply that is no longer allowed sends nothing."""
    outcome: list[Status] = ["passed"]

    async def run(a: TicketSystemAdapter) -> None:
        if not await _supported(a):
            return
        if target.reply_ticket_id is None:
            outcome[0] = "skipped"
            return
        port = _port(a)
        text = f"Conformance reply {uuid.uuid4().hex}"
        before = await port.get_reply_context(target.reply_ticket_id)
        await _refuses_after_the_deadline(port, before)
        await _refuses_when_no_longer_allowed(port, before)
        request = reply_request(before, text)
        first = await port.send_customer_reply(request)
        require(not first.already_existed, "first reply not reported as new")
        found = await port.find_customer_reply(request.lookup())
        require(found is not None and found.message_ref == first.message_ref, "reply not found")
        second = await port.send_customer_reply(request)
        require(second.already_existed, "a repeated reply was sent again")
        after = await port.get_reply_context(target.reply_ticket_id)
        bodies = [e.body for e in after.entries if text in e.body]
        require(bodies == [text], "the reply was stored twice, or changed (marker added?)")
        require(after.context_token != before.context_token, "a reply did not change context_token")
        try:
            await port.send_customer_reply(reply_request(before, f"{text} other"))
        except StaleContextError:
            return
        require(False, "a stale conversation was accepted")

    await with_adapter(target, run)
    return outcome[0]


async def conf_18(target: ConformanceTarget) -> Status:
    """A lost answer raises ``WriteTimeoutUnknownOutcome``; the one message is found."""
    config = target.fault_config("reply_timeout_after_commit")
    outcome: list[Status] = ["passed"]

    async def run(a: TicketSystemAdapter) -> None:
        if not await _supported(a):
            return
        if config is None or target.reply_ticket_id is None:
            outcome[0] = "skipped"
            return
        port = _port(a)
        text = f"Conformance timeout reply {uuid.uuid4().hex}"
        request = reply_request(await port.get_reply_context(target.reply_ticket_id), text)
        try:
            await port.send_customer_reply(request)
        except WriteTimeoutUnknownOutcome:
            pass
        else:
            require(False, "injected timeout did not raise WriteTimeoutUnknownOutcome")
        after = await port.get_reply_context(target.reply_ticket_id)
        count = sum(1 for e in after.entries if e.body == text)
        require(count == 1, f"adapter retried the reply: {count} messages stored")
        require(await port.find_customer_reply(request.lookup()) is not None, "reply not found")

    await with_adapter(target, run, config)
    return outcome[0]
