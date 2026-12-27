"""``FakeFullAdapter`` with the ticket search of adapter API 1.3, for tests.

``not_indexed`` holds ids of tickets that the index has not seen yet; ``refused_filters`` names
filters this helpdesk cannot apply.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .capabilities import AdapterCapabilities
from .errors import CapabilityNotSupportedError, ValidationAdapterError
from .fake_extras import FakeFullAdapter
from .models import CanonicalDirectory, DirectoryItem
from .search import StatusCount, TicketListItem, TicketPage, TicketQuery, is_visible

STATUSES = {"open": "Open", "waiting": "Waiting on customer", "closed": "Closed"}
_Filter = Callable[[TicketListItem, Any], bool]
FILTERS: dict[str, _Filter] = {
    "text": lambda t, text: all(
        w in f"{t.subject}\n{t.excerpt}".casefold() for w in text.casefold().split()
    ),
    "status_refs": lambda t, refs: t.status_ref in refs,
    "state": lambda t, state: t.state == state,
    "assigned_staff_ref": lambda t, ref: t.assigned_staff_ref == ref,
    "unassigned": lambda t, _: t.assigned_staff_ref is None,
    "created_after": lambda t, at: t.created_at >= at,
    "created_before": lambda t, at: t.created_at < at,
    "updated_after": lambda t, at: t.updated_at >= at,
    "updated_before": lambda t, at: t.updated_at < at,
}


class FakeSearchAdapter(FakeFullAdapter):
    statuses: dict[str, str] = STATUSES
    refused_filters: frozenset[str] = frozenset()

    def __init__(self, **values: Any) -> None:
        super().__init__(**values)
        self.not_indexed: set[str] = set()
        self.queries: list[TicketQuery] = []

    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_ticket_search": True})

    async def list_directory_and_acl(self) -> CanonicalDirectory:
        directory = await super().list_directory_and_acl()
        items = [DirectoryItem(ref=ref, name=name) for ref, name in self.statuses.items()]
        return directory.model_copy(update={"statuses": items})

    async def _found(self, query: TicketQuery) -> list[TicketListItem]:
        self._read_fault()
        self.queries.append(query)
        wanted = {name: getattr(query, name) for name in FILTERS if getattr(query, name)}
        if refused := self.refused_filters & wanted.keys():
            raise CapabilityNotSupportedError(f"no filter for {sorted(refused)}")
        indexed = [tid for tid in self._tickets if tid not in self.not_indexed]
        items = [TicketListItem.of(await self.get_ticket_bundle(tid)) for tid in indexed]
        found = [
            t
            for t in items
            if is_visible(t.acl_scope, query.acl_scopes)
            and all(FILTERS[name](t, value) for name, value in wanted.items())
        ]
        newest_first = query.sort == "updated_desc"
        return sorted(found, key=lambda t: (t.updated_at, t.ticket_id), reverse=newest_first)

    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        found = await self._found(query)
        if not (query.cursor or "0").isdecimal():
            raise ValidationAdapterError("unknown cursor")
        start = int(query.cursor or 0)
        end = start + query.limit
        return TicketPage(
            items=found[start:end],
            next_cursor=str(end) if end < len(found) else None,
            total=len(found),
            searched_fields=("subject", "description"),
        )

    async def count_tickets_by_status(self, query: TicketQuery) -> list[StatusCount]:
        found = await self._found(query)
        refs = query.status_refs or tuple(self.statuses)
        return [
            StatusCount(status_ref=ref, count=sum(t.status_ref == ref for t in found))
            for ref in refs
        ]
