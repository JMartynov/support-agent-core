"""Optional port (API 1.3): search and list tickets, and count them per status (H-16)."""

from __future__ import annotations

from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import ConfigDict, Field, StringConstraints, model_validator

from .models import AwareDatetime, Canonical, CanonicalTicketBundle, TicketState

SEARCH_METHODS: tuple[str, ...] = ("search_tickets", "count_tickets_by_status")
MAX_SEARCH_TEXT = 200
MAX_SEARCH_LIMIT = 50
#: Long enough that personal data is masked before the core shortens the text.
MAX_EXCERPT = 2000
TicketSort = Literal["updated_desc", "updated_asc"]


class TicketQuery(Canonical):
    """``after`` includes the moment itself, ``before`` does not. Empty ``status_refs``: any."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    acl_scopes: tuple[str, ...]
    #: Not in ``repr``: a search text can hold personal data and must not reach a log.
    text: (
        Annotated[
            str,
            StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_SEARCH_TEXT),
        ]
        | None
    ) = Field(default=None, repr=False)
    status_refs: tuple[str, ...] = ()
    state: TicketState | None = None
    assigned_staff_ref: str | None = None
    #: Only tickets without an owner.
    unassigned: bool = False
    sort: TicketSort = "updated_desc"
    created_after: AwareDatetime | None = None
    created_before: AwareDatetime | None = None
    updated_after: AwareDatetime | None = None
    updated_before: AwareDatetime | None = None
    limit: int = Field(default=20, ge=1, le=MAX_SEARCH_LIMIT)
    #: ``next_cursor`` of the page before, only with the same query.
    cursor: str | None = None

    @model_validator(mode="after")
    def _one_owner_filter(self) -> Self:
        if self.unassigned and self.assigned_staff_ref is not None:
            raise ValueError("unassigned and assigned_staff_ref exclude each other")
        return self


class TicketListItem(Canonical):
    ticket_id: str
    number: str | None = None
    subject: str
    #: The beginning of the description, not shortened further by the adapter.
    excerpt: str = Field(default="", max_length=MAX_EXCERPT)
    status_ref: str
    state: TicketState | None = None
    priority_ref: str | None = None
    assigned_staff_ref: str | None = None
    acl_scope: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @classmethod
    def of(cls, bundle: CanonicalTicketBundle) -> TicketListItem:
        """The list form of a ticket that was read directly. From the whole ticket: a cut text could
        end in the middle of a value that the core masks (issue #147)."""
        bundle = bundle.untrimmed or bundle
        messages = (e for e in bundle.entries if e.kind == "client")
        first = min(messages, key=lambda e: e.created_at, default=None)
        excerpt = first.body[:MAX_EXCERPT] if first else ""
        return cls.model_validate({**bundle.model_dump(), "excerpt": excerpt})


class TicketPage(Canonical):
    items: list[TicketListItem] = Field(default_factory=list)
    next_cursor: str | None = None
    #: Visible tickets only; ``None``: not known.
    total: int | None = Field(default=None, ge=0)
    #: What ``text`` was compared with, in words for a person ("subject", "description").
    searched_fields: tuple[str, ...] = ()
    #: The helpdesk's index can miss recent changes.
    may_lag: bool = True


class StatusCount(Canonical):
    status_ref: str
    state: TicketState | None = None
    #: ``None``: not known, never 0 for that.
    count: int | None = Field(default=None, ge=0)


def last_contact(bundle: CanonicalTicketBundle) -> AwareDatetime:
    """``updated_at`` in the lists of an adapter with ``ticket_list_updated="last_contact"``."""
    entries = (bundle.untrimmed or bundle).entries
    contacts = (e.created_at for e in entries if e.kind in ("client", "staff"))
    return max([bundle.created_at, *contacts])


def is_visible(acl_scope: str | None, acl_scopes: tuple[str, ...]) -> bool:
    """The one rule for access: a ticket without a scope is visible to everybody."""
    return acl_scope is None or acl_scope in acl_scopes


@runtime_checkable
class TicketSearch(Protocol):
    """Offered with ``AdapterCapabilities.supports_ticket_search``. A filter that cannot be applied
    raises ``CapabilityNotSupportedError``; it is never ignored."""

    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        """Visible tickets in the order of ``query.sort``."""
        ...

    async def count_tickets_by_status(self, query: TicketQuery) -> list[StatusCount]:
        """Visible tickets per status, zeros included; ``limit`` and ``cursor`` have no effect."""
        ...
