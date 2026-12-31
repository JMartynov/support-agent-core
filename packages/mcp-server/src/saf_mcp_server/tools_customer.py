"""The part ``other_tickets`` of ``read_ticket``: what else this customer has open or had.

The adapter gets the scopes and applies them before it cuts the list; they are checked again here.
What is shown is remembered (``other_tickets.remembering``) and is no evidence for a note or a reply
to this ticket.

What tickets outside the scopes can still change: the time that the answer takes, and, only where a
customer has so many tickets that the adapter reaches its fixed limit of requests, ``has_more``
(``None`` instead of a certain answer) and which visible tickets were reached. So a short list with
``None`` lets a reader suspect that tickets were left out, never how many or which.
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import TypeVar

from saf_adapter_sdk import (
    MAX_OUTPUT_TOKENS,
    CapabilityNotSupportedError,
    CustomerUnclearError,
    NotFoundError,
    TicketFinder,
    TicketListItem,
    TicketSummary,
    is_visible,
)
from saf_core.memory.earlier import MAX_CHARS, EarlierCase

from . import customer_memory
from .models import CustomerTicket, CustomerTickets, CustomerTicketsWithSummaries, EarlierSummary
from .service import McpBackend, TicketView, tool_error
from .tools_read import cut, tokens
from .tools_search import (
    SIZES,
    SUBJECT_CHARS,
    _failures_recorded,
    _record,
    _suspicious,
    about_test_list,
)
from .tools_search import _texts as masked_texts
from .tools_search import _wrapped as wrapped

log = logging.getLogger(__name__)
PART = "other_tickets"
SHOWN = 10
#: One more than is shown tells whether there are more.
ASKED = SHOWN + 1
T = TypeVar("T")
NOTE = (
    "The customer's own first, then the organisation's, each newest created first: "
    f"at most {SHOWN}. "
    "Tickets of the organisation are listed only where the helpdesk names one organisation."
)
MORE = " There are more tickets than listed here."
#: Not why: the reason could be a ticket that must stay hidden.
UNKNOWN = (
    " There may be more tickets, and newer ones, than listed here; the helpdesk shows them all."
)
NO_CUSTOMER = " The helpdesk names no customer for this ticket."
NOT_OFFERED = "this helpdesk connection cannot list the other tickets of a customer"
UNCLEAR = (
    "it is not clear whose tickets to list: the helpdesk names several customers for this ticket. "
    "Say so, do not guess, and look in the helpdesk"
)
#: One error for every failure, so that it does not tell which ticket could not be read or why.
NOT_READ = "the other tickets could not be read now; try again later or look in the helpdesk"


async def customer_tickets(backend: McpBackend, view: TicketView) -> CustomerTickets:
    flags = [PART]
    async with _failures_recorded(backend, "read_ticket", flags):
        found = await _customer_tickets(backend, view)
        if isinstance(found, CustomerTicketsWithSummaries) and found.earlier_summaries:
            flags.append(customer_memory.SHOWN_FLAG)
        _record(backend, "read_ticket", flags, result_count=len(found.tickets))
        return found


async def _customer_tickets(backend: McpBackend, view: TicketView) -> CustomerTickets:
    listed = await _listed(backend, view.bundle.ticket_id)
    visible = [t for t in listed if await _may_see(backend, t)]
    names = await backend.names()
    rows = []
    for ticket in visible[:SHOWN]:
        name = names.name("status_ref", ticket.status_ref) if names else None
        rows.append(_row(ticket, name or ticket.status_ref))
    note = " ".join([NOTE, *about_test_list(backend)])
    has_more = _has_more(backend, listed, visible)
    if has_more is not False:
        note += MORE if has_more and _is_complete(listed) else UNKNOWN
    if view.bundle.requester_ref is None:
        note += NO_CUSTOMER
    result = CustomerTickets(tickets=rows, has_more=has_more, note=note)
    if backend.memory is None:
        return _fitting(result)
    listed_rows = zip(visible, rows, strict=False)  # ``rows`` are the first of ``visible``
    fine = [ticket for ticket, row in listed_rows if not row.prompt_injection_suspected]
    earlier = customer_memory.earlier(backend.memory, backend.auth.tenant_id, view, fine)
    if earlier and (whole := _with_earlier(result, earlier)) is not None:
        return whole
    unread = customer_memory.NOT_READ if earlier is None else ""
    return _fitting(_with_summaries(result, [], unread))


def _with_summaries(
    result: CustomerTickets, shown: list[EarlierSummary], more: str
) -> CustomerTicketsWithSummaries:
    fields = {**dict(result), "note": result.note + more, "earlier_summaries": shown}
    return CustomerTicketsWithSummaries(**fields)


def _with_earlier(result: CustomerTickets, earlier: list[EarlierCase]) -> CustomerTickets | None:
    """``None``: they would leave too little room for the subjects."""
    shown = [
        EarlierSummary(
            ticket_id=case.ticket_id, as_of=case.as_of, text=wrapped(case.text, MAX_CHARS)
        )
        for case in earlier
    ]
    return _fitted(_with_summaries(result, shown, customer_memory.ABOUT), SIZES[:3])


def _is_complete(listed: list[TicketSummary]) -> bool:
    """``False``: newer visible tickets can be missing, however many are listed."""
    return bool(getattr(listed, "is_complete", True))


def _has_more(
    backend: McpBackend, listed: list[TicketSummary], visible: list[TicketSummary]
) -> bool | None:
    """``None`` also when an adapter filled its list with tickets that were dropped here, and in a
    test run: "no more" would be a statement about tickets outside the test."""
    if len(visible) > SHOWN:
        return True
    is_whole = _is_complete(listed) and len(listed) < ASKED
    return False if is_whole and backend.test_ticket_allowlist is None else None


async def _read(backend: McpBackend, op: Callable[[], Awaitable[T]]) -> T:
    try:
        return await backend.guarded(op)
    except (NotFoundError, CustomerUnclearError, CapabilityNotSupportedError):
        raise
    except Exception as exc:  # noqa: BLE001 - see ``NOT_READ``
        log.warning("other tickets of a customer not read: %s", type(exc).__name__)
        raise tool_error("OTHER_TICKETS_NOT_READ", NOT_READ) from None


async def _finder(backend: McpBackend) -> TicketFinder:
    port = backend.adapter
    caps = await backend.answered(backend.capabilities)
    if not (caps.supports_ticket_finder and isinstance(port, TicketFinder)):
        raise tool_error("OTHER_TICKETS_NOT_OFFERED", NOT_OFFERED)
    return port


async def _listed(backend: McpBackend, ticket_id: str) -> list[TicketSummary]:
    port = await _finder(backend)
    # An adapter from before the keyword filters nothing: then only the check here counts.
    filters = "acl_scopes" in inspect.signature(port.list_customer_tickets).parameters
    more = {"acl_scopes": backend.auth.acl_scopes} if filters else {}
    try:
        return await _read(backend, lambda: port.list_customer_tickets(ticket_id, ASKED, **more))
    except NotFoundError:
        raise tool_error("OTHER_TICKETS_NOT_READ", NOT_READ) from None
    except CustomerUnclearError:
        raise tool_error("CUSTOMER_UNCLEAR", UNCLEAR) from None
    except CapabilityNotSupportedError:
        raise tool_error("OTHER_TICKETS_NOT_OFFERED", NOT_OFFERED) from None


async def _may_see(backend: McpBackend, ticket: TicketSummary) -> bool:
    if not backend.in_test_list(ticket.ticket_id):  # before a read: its errors would tell of it
        return False
    scope = ticket.acl_scope
    if not ticket.is_scope_known:
        try:
            read = await _read(backend, lambda: backend.adapter.get_ticket_bundle(ticket.ticket_id))
        except NotFoundError:  # deleted since, or not for these credentials
            return False
        if read.ticket_id != ticket.ticket_id:
            return False
        scope = read.acl_scope
    return is_visible(scope, backend.auth.acl_scopes)


def _row(ticket: TicketSummary, status: str) -> CustomerTicket:
    item = TicketListItem.model_validate(ticket.model_dump())
    return CustomerTicket(
        ticket_id=ticket.ticket_id,
        number=ticket.number,
        subject=cut(masked_texts(item)[0], SUBJECT_CHARS),
        status_name=status,
        state=ticket.state,
        customer="same_customer" if ticket.same_customer else "same_organisation",
        updated_at=ticket.updated_at,
        prompt_injection_suspected=_suspicious(item),
    )


def _fitting(result: CustomerTickets) -> CustomerTickets:
    fitted = _fitted(result, SIZES)
    if fitted is None:
        raise tool_error("RESULT_TOO_LARGE")
    return fitted


def _fitted(result: CustomerTickets, sizes: Sequence[tuple[int, int]]) -> CustomerTickets | None:
    """The same tickets with shorter subjects, never fewer."""
    for size, _ in sizes:
        rows = [
            row.model_copy(update={"subject": wrapped(row.subject, size)}) for row in result.tickets
        ]
        fitted = result.model_copy(update={"tickets": rows})
        if tokens(fitted) <= MAX_OUTPUT_TOKENS:
            return fitted
    return None
