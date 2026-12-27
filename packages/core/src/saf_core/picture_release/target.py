"""Is this ticket a test target? The same proof as for customer replies: a test system **and** a
recipient on the connector's test allowlist (``ReplyContext.is_test_target``). Asked at the release
and again when the picture is shown."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from saf_adapter_sdk import (
    CustomerReplyAdapter,
    ReplyContext,
    ReplyNotPossibleError,
    TicketSystemAdapter,
)

from ..replies.models import ReplyRefused

#: Runs a question to the helpdesk, for example with the limits of the MCP server.
Ask = Callable[[Callable[[], Awaitable[ReplyContext]]], Awaitable[ReplyContext]]


async def _directly(question: Callable[[], Awaitable[ReplyContext]]) -> ReplyContext:
    return await question()


async def _reply_port(adapter: TicketSystemAdapter) -> CustomerReplyAdapter:
    caps = await adapter.get_capabilities()
    if not caps.supports_customer_replies or not isinstance(adapter, CustomerReplyAdapter):
        raise ReplyRefused("not_a_test_target", "adapter_has_no_customer_replies")
    return adapter


async def target_basis(adapter: TicketSystemAdapter, ticket_id: str, ask: Ask = _directly) -> str:
    """Why it is one, as a label. ``ReplyRefused`` if that is not proven, also where the connector
    has no customer replies or the ticket has no conversation."""
    port = await _reply_port(adapter)
    try:
        context = await ask(lambda: port.get_reply_context(ticket_id))
    except ReplyNotPossibleError as exc:
        raise ReplyRefused("not_a_test_target", exc.reason) from None
    if context.is_test_target is not True or context.ticket_id != ticket_id:
        raise ReplyRefused("not_a_test_target")
    return context.test_target_basis or "test_target"
