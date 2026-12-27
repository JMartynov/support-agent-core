"""Optional port (API 1.2): find a ticket by its visible number, and a customer's other tickets."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol, runtime_checkable

from .errors import AdapterError
from .models import AwareDatetime, Canonical, CanonicalTicketBundle, TicketState

FINDER_METHODS: tuple[str, ...] = ("find_ticket_id", "list_customer_tickets")


class CustomerUnclearError(AdapterError):
    """The helpdesk names several customers for the ticket. The adapter does not choose."""


class TicketSummary(Canonical):
    ticket_id: str
    number: str | None = None
    subject: str
    status_ref: str
    state: TicketState | None = None
    #: ``False``: another customer of the same organisation.
    same_customer: bool
    acl_scope: str | None = None
    #: ``False``: ``acl_scope`` says nothing, so the caller must read the ticket to know who may
    #: see it.
    is_scope_known: bool = False
    created_at: AwareDatetime
    updated_at: AwareDatetime

    @classmethod
    def of(cls, bundle: CanonicalTicketBundle, *, same_customer: bool) -> TicketSummary:
        known = {"same_customer": same_customer, "is_scope_known": True}
        return cls.model_validate({**bundle.model_dump(), **known})


class TicketSummaries(list[TicketSummary]):
    """``is_complete=False``: the adapter stopped at a limit of its own (such as a number of
    requests) before it found ``limit`` visible tickets, or before it knew that these are the
    newest. There may be more, and newer ones."""

    def __init__(self, tickets: Iterable[TicketSummary] = (), *, is_complete: bool = True) -> None:
        super().__init__(tickets)
        self.is_complete = is_complete


@runtime_checkable
class TicketFinder(Protocol):
    """Offered with ``AdapterCapabilities.supports_ticket_finder``."""

    async def find_ticket_id(self, number: str) -> str | None:
        """The id of the one visible ticket with this number; ``None`` for no or several matches,
        never a guess."""
        ...

    async def list_customer_tickets(
        self, ticket_id: str, limit: int = 10, *, acl_scopes: tuple[str, ...] | None = None
    ) -> list[TicketSummary]:
        """Other tickets of the same customer, then of the same organisation, the newest created
        first, never ``ticket_id`` itself. Only what the credentials may see and, with
        ``acl_scopes``, only what ``is_visible`` allows: filtered before anything is cut, so that a
        ticket outside them changes nothing. ``TicketSummaries`` says when a limit of the adapter
        was reached. ``CustomerUnclearError`` instead of a guess."""
        ...
