"""Conformance check of adapter API 2.2: CONF-28, a sent reply in the timeline (core #86)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from .conformance_base import Status, require, with_adapter
from .conformance_replies import reply_request
from .protocol import TicketSystemAdapter
from .replies import CustomerReplyAdapter

if TYPE_CHECKING:
    from .conformance import ConformanceTarget


async def conf_28(target: ConformanceTarget) -> Status:
    """``message_ref`` of exactly one staff entry is the reference that the sending returned. An
    adapter that sets it on no message passes: it does not offer this."""
    outcome: list[Status] = ["passed"]

    async def run(a: TicketSystemAdapter) -> None:
        if not (await a.get_capabilities()).supports_customer_replies:
            return
        if target.reply_ticket_id is None:
            outcome[0] = "skipped"
            return
        require(isinstance(a, CustomerReplyAdapter), "reply capability without its methods")
        assert isinstance(a, CustomerReplyAdapter)
        context = await a.get_reply_context(target.reply_ticket_id)
        request = reply_request(context, f"Conformance reply {uuid.uuid4().hex}")
        sent = await a.send_customer_reply(request)
        entries = (await a.get_ticket_bundle(target.reply_ticket_id)).entries
        if all(e.message_ref is None for e in entries):
            return
        found = [e.kind for e in entries if e.message_ref == sent.message_ref]
        require(found == ["staff"], "message_ref does not lead to exactly one staff entry")

    await with_adapter(target, run)
    return outcome[0]
