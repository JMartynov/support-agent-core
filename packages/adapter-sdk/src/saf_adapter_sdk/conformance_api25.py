"""Conformance checks of adapter API 2.5.

CONF-29: no field change without an approval. CONF-30: a write that was certainly not sent.
CONF-31: a ticket that changes while the list of changes is read."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from .conformance_api12 import VISIBLE_FIELDS, other_value
from .conformance_base import CheckFailed, Status, require, with_adapter
from .conformance_replies import reply_request
from .errors import AdapterError, CapabilityNotSupportedError, WriteNotSentError
from .models import MetadataPatch
from .protocol import TicketSystemAdapter
from .replies import CustomerReplyAdapter

if TYPE_CHECKING:
    from .conformance import ConformanceTarget


def _cid() -> str:
    return f"conf-{uuid.uuid4().hex[:12]}"


# ------------------------------------------------------------------ CONF-29


async def _refuses_to_apply(
    a: TicketSystemAdapter, ticket_id: str, patch: MetadataPatch, version: str
) -> None:
    """With the present version, so that only the missing approval can be the reason."""
    names = ", ".join(patch.model_dump(exclude_none=True))
    try:
        await a.update_metadata(ticket_id, patch, _cid(), version, mode="apply")
    except CapabilityNotSupportedError:
        now = await a.get_ticket_version(ticket_id)
        require(now == version, f"update_metadata refused {names} and changed the ticket")
        return
    require(False, f"update_metadata applied {names} without an approval")


async def conf_29(target: ConformanceTarget) -> Status:
    """``update_metadata`` never changes a ticket, because it knows no approval."""

    async def run(a: TicketSystemAdapter) -> None:
        ticket_id = target.ticket_id
        bundle = await a.get_ticket_bundle(ticket_id)
        patches = [
            MetadataPatch.model_validate({name: await other_value(a, name, bundle)})
            for name in VISIBLE_FIELDS
        ]
        version = await a.get_ticket_version(ticket_id)
        for patch in [*patches, MetadataPatch(tags=["conf"])]:
            await _refuses_to_apply(a, ticket_id, patch, version)
        result = await a.update_metadata(ticket_id, patches[0], _cid(), version)
        require(result.dry_run, "update_metadata without a mode is no dry run")
        now = await a.get_ticket_version(ticket_id)
        require(now == version, "a dry run of update_metadata changed the ticket")

    await with_adapter(target, run)
    return "passed"


# ------------------------------------------------------------------ CONF-30


async def _says_not_sent(write: Callable[[], Awaitable[object]], what: str) -> None:
    try:
        await write()
    except WriteNotSentError:
        return
    except AdapterError as exc:
        require(False, f"a {what} without a connection raised {type(exc).__name__}")
    require(False, f"a {what} without a connection was sent, perhaps by a second attempt")


async def _note_is_not_sent(a: TicketSystemAdapter, ticket_id: str) -> None:
    cid = _cid()
    await _says_not_sent(lambda: a.add_internal_note(ticket_id, "not sent", cid), "note")
    found = await a.find_note_by_correlation_id(ticket_id, cid)
    require(found is None, "a note was reported as not sent and is stored")
    again = await a.add_internal_note(ticket_id, "not sent", cid)
    require(not again.already_existed, "the next attempt found a note that was not sent")


async def _reply_is_not_sent(a: TicketSystemAdapter, ticket_id: str) -> None:
    require(isinstance(a, CustomerReplyAdapter), "reply capability without its methods")
    assert isinstance(a, CustomerReplyAdapter)
    port: CustomerReplyAdapter = a
    context = await port.get_reply_context(ticket_id)
    request = reply_request(context, f"Conformance unsent reply {uuid.uuid4().hex}")
    await _says_not_sent(lambda: port.send_customer_reply(request), "reply")
    found = await port.find_customer_reply(request.lookup())
    require(found is None, "a reply was reported as not sent and is stored")


async def conf_30(target: ConformanceTarget) -> Status:
    """Without a connection for the write, the adapter says so with ``WriteNotSentError``. That an
    unclear outcome is never called "not sent" is in CONF-10 and CONF-18."""
    config, ticket_id = target.not_sent_config, target.reply_ticket_id
    if config is None:
        return "passed"  # an adapter may treat every lost write as unclear; see the hint

    async def note(a: TicketSystemAdapter) -> None:
        await _note_is_not_sent(a, target.ticket_id)

    async def reply(a: TicketSystemAdapter) -> None:
        if ticket_id is not None and (await a.get_capabilities()).supports_customer_replies:
            await _reply_is_not_sent(a, ticket_id)

    for part in (note, reply):
        await with_adapter(target, part, config)
    return "passed"


# ------------------------------------------------------------------ CONF-31

MAX_PAGES = 10_000


async def _sweep(
    a: TicketSystemAdapter,
    cursor: str | None,
    change: Callable[[], Awaitable[None]] | None,
    at: str,
) -> tuple[dict[str, str], str | None, bool]:
    """All pages. ``change`` runs once, after the page with the ticket ``at``, if more follow.
    Returns the last version of every ticket, the last cursor and whether ``change`` ran."""
    seen: dict[str, str] = {}
    changed = False
    for _ in range(MAX_PAGES):
        batch = await a.pull_changes(cursor)
        seen.update({item.ticket_id: item.version_token for item in batch.items})
        cursor = batch.next_cursor
        if not batch.has_more or cursor is None:
            return seen, cursor, changed
        if change is not None and not changed and at in seen:
            await change()
            changed = True
    raise CheckFailed("pull_changes did not terminate")


async def conf_31(target: ConformanceTarget) -> Status:
    """A ticket changes between two pages: no other ticket is lost, and the change arrives."""
    if target.changes_config is None:
        return "passed"  # see the hint
    ticket_id = target.ticket_id

    async def run(a: TicketSystemAdapter) -> None:
        async def change() -> None:
            await a.add_internal_note(ticket_id, "change between two pages", _cid())

        before, _, _ = await _sweep(a, None, None, ticket_id)
        seen, cursor, changed = await _sweep(a, None, change, ticket_id)
        require(changed, "'changes_config' gives no page after the one with 'ticket_id'")
        lost = sorted(set(before) - set(seen))
        require(not lost, f"a change between two pages hid the tickets {', '.join(lost)}")
        later, _, _ = await _sweep(a, cursor, None, ticket_id)
        now = await a.get_ticket_version(ticket_id)
        require({**seen, **later}[ticket_id] == now, "a change between two pages is missing")

    await with_adapter(target, run, target.changes_config)
    return "passed"
