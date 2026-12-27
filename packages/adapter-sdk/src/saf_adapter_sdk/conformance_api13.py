"""Conformance check of adapter API 1.3: CONF-26, the ticket search (H-16)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from .conformance_base import CheckFailed, Status, require, with_adapter
from .errors import AdapterError, CapabilityNotSupportedError, NotFoundError
from .errors import ValidationAdapterError as InvalidValue
from .models import CanonicalTicketBundle
from .protocol import TicketSystemAdapter
from .search import (
    StatusCount,
    TicketListItem,
    TicketPage,
    TicketQuery,
    TicketSearch,
    is_visible,
    last_contact,
)

if TYPE_CHECKING:
    from .conformance import ConformanceTarget

MAX_PAGES = 1000
UNKNOWN = "conf-0-unknown"
_SAME = ("number", "subject", "status_ref", "state", "acl_scope", "created_at", "updated_at")


@dataclass(frozen=True)
class SearchExample:
    """Emulator data for CONF-26. ``text`` finds ``ticket_id`` with ``acl_scopes`` and would also
    find ``hidden_ticket_id``, whose scope is not among them. At least two tickets are visible."""

    acl_scopes: tuple[str, ...]
    text: str
    ticket_id: str
    hidden_ticket_id: str


async def _refused(call: Callable[[], Awaitable[object]], *errors: type[AdapterError]) -> bool:
    try:
        await call()
    except errors:
        return True
    return False


async def _all(port: TicketSearch, query: TicketQuery) -> list[TicketListItem]:
    """Every page of a query, with the promises about pages checked."""
    found: list[TicketListItem] = []
    totals: set[int | None] = set()
    for _ in range(MAX_PAGES):
        page = await port.search_tickets(query)
        require(type(page) is TicketPage, "search_tickets type")
        require(len(page.items) <= query.limit, "a page is longer than the limit")
        found += page.items
        require(len(_ids(found)) == len(found), "a ticket is listed twice")
        totals.add(page.total)
        if page.next_cursor is None:
            break
        query = query.model_copy(update={"cursor": page.next_cursor})
    else:
        raise CheckFailed("search_tickets did not terminate")
    require(totals <= {None, len(found)}, "total is not the number of visible tickets")
    times = [t.updated_at for t in found]
    ordered = sorted(times, reverse=query.sort == "updated_desc")
    require(times == ordered, f"the tickets are not in the order {query.sort}")
    return found


def _ids(items: list[TicketListItem]) -> set[str]:
    return {t.ticket_id for t in items}


async def _access(
    port: TicketSearch, example: SearchExample, hidden: CanonicalTicketBundle
) -> None:
    narrow = TicketQuery(acl_scopes=example.acl_scopes, text=example.text)
    require(
        hidden.acl_scope is not None and not is_visible(hidden.acl_scope, example.acl_scopes),
        "the hidden example ticket is not hidden",
    )
    scopes = (*example.acl_scopes, str(hidden.acl_scope))
    wide = narrow.model_copy(update={"acl_scopes": scopes})
    require(hidden.ticket_id in _ids(await _all(port, wide)), "the hidden example does not match")
    for query in (narrow, narrow.model_copy(update={"text": None})):
        items = await _all(port, query)
        visible = all(is_visible(t.acl_scope, example.acl_scopes) for t in items)
        require(visible, "a ticket outside the scopes is listed")
        require(hidden.ticket_id not in _ids(items), "a hidden ticket is listed without its scope")
    await _wide_cursor(port, wide, example)


async def _wide_cursor(port: TicketSearch, wide: TicketQuery, example: SearchExample) -> None:
    """A cursor of a search that may see more gives nothing more to one that may see less."""
    first = await port.search_tickets(wide.model_copy(update={"limit": 1}))
    if first.next_cursor is None:
        return
    query = wide.model_copy(
        update={"acl_scopes": example.acl_scopes, "cursor": first.next_cursor, "limit": 50}
    )
    try:
        page = await port.search_tickets(query)
    except (InvalidValue, NotFoundError):
        return
    require(
        example.hidden_ticket_id not in _ids(page.items), "a cursor shows a ticket of other scopes"
    )


async def _pages(port: TicketSearch, everything: TicketQuery) -> None:
    whole = await _all(port, everything)
    require(len(whole) > 1, "the example needs two visible tickets")
    single = await _all(port, everything.model_copy(update={"limit": 1}))
    require(_ids(single) == _ids(whole), "small pages lose tickets")
    oldest_first = await _all(port, everything.model_copy(update={"sort": "updated_asc"}))
    require(_ids(oldest_first) == _ids(whole), "the order changes which tickets are listed")


async def _filters(
    port: TicketSearch, everything: TicketQuery, bundle: CanonicalTicketBundle
) -> None:
    """Each filter keeps the ticket with its own value and drops it with another one."""
    second = timedelta(seconds=1)
    cases: dict[str, tuple[Any, Any]] = {
        "status_refs": ((bundle.status_ref,), (UNKNOWN,)),
        "assigned_staff_ref": (bundle.assigned_staff_ref, UNKNOWN),
        "unassigned": (None, True) if bundle.assigned_staff_ref else (True, None),
        "created_after": (bundle.created_at, bundle.created_at + second),
        "created_before": (bundle.created_at + second, bundle.created_at),
        "updated_after": (bundle.updated_at, bundle.updated_at + second),
        "updated_before": (bundle.updated_at + second, bundle.updated_at),
        "state": (bundle.state, "closed" if bundle.state != "closed" else "open"),
    }
    for name, (own, other) in cases.items():
        for value, expected in ((own, True), (other, False)):
            if value is None:
                continue
            query = everything.model_copy(update={name: value})
            try:
                found = bundle.ticket_id in _ids(await _all(port, query))
            except CapabilityNotSupportedError:
                continue  # said openly
            except InvalidValue:
                found = False  # a value the helpdesk does not know
            require(found == expected, f"the filter {name} is ignored or wrong")


async def _text(port: TicketSearch, example: SearchExample, bundle: CanonicalTicketBundle) -> None:
    query = TicketQuery(acl_scopes=example.acl_scopes, text=example.text)
    page = await port.search_tickets(query)
    require(bool(page.searched_fields), "searched_fields is empty")
    item = next((t for t in await _all(port, query) if t.ticket_id == bundle.ticket_id), None)
    if item is None:
        raise CheckFailed("the example ticket is not found by its text")
    differs = [name for name in _SAME if getattr(item, name) != getattr(bundle, name)]
    require(not differs, f"the list and the ticket differ: {differs}")
    nothing = await _all(port, query.model_copy(update={"text": UNKNOWN}))
    require(not nothing, "an unknown text finds tickets")


async def _counts(a: TicketSystemAdapter, port: TicketSearch, everything: TicketQuery) -> None:
    counts = await port.count_tickets_by_status(everything)
    require(all(type(c) is StatusCount for c in counts), "count_tickets_by_status type")
    refs = [c.status_ref for c in counts]
    require(len(refs) == len(set(refs)), "a status is counted twice")
    known = {s.ref for s in (await a.list_directory_and_acl()).statuses}
    require(known <= set(refs), "a status is missing from the counts")
    listed = [t.status_ref for t in await _all(port, everything)]
    require(set(listed) <= set(refs), "a status of a listed ticket is not counted")
    for c in counts:
        right = c.count is None or c.count == listed.count(c.status_ref)
        require(right, "a count is not the number of visible tickets")


async def _refuses(port: TicketSearch) -> None:
    query = TicketQuery(acl_scopes=())
    for call in (port.search_tickets, port.count_tickets_by_status):
        refused = await _refused(
            lambda call=call: call(query),  # type: ignore[misc]
            CapabilityNotSupportedError,
        )
        require(refused, "a search method worked without the capability")


async def _check(a: TicketSystemAdapter, port: TicketSearch, example: SearchExample) -> None:
    bundle = await a.get_ticket_bundle(example.ticket_id)
    if (await a.get_capabilities()).ticket_list_updated == "last_contact":
        bundle = bundle.model_copy(update={"updated_at": last_contact(bundle)})
    everything = TicketQuery(acl_scopes=example.acl_scopes)
    await _text(port, example, bundle)
    await _access(port, example, await a.get_ticket_bundle(example.hidden_ticket_id))
    await _pages(port, everything)
    await _filters(port, everything, bundle)
    await _counts(a, port, everything)


async def conf_26(target: ConformanceTarget) -> Status:
    """The search shows and counts visible tickets only, and ignores no filter."""
    outcome: list[Status] = ["passed"]

    async def run(a: TicketSystemAdapter) -> None:
        supported = (await a.get_capabilities()).supports_ticket_search
        port = a if isinstance(a, TicketSearch) else None
        require(port is not None or not supported, "search capability without its methods")
        if port is None:
            return
        if not supported:
            await _refuses(port)
        elif target.search is None:
            outcome[0] = "skipped"
        else:
            await _check(a, port, target.search)

    await with_adapter(target, run)
    return outcome[0]
