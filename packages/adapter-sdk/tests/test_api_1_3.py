"""Adapter API 1.3: ticket search (H-16); CONF-26 must find adapters that break its promises."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError
from saf_adapter_sdk import (
    AdapterCapabilities,
    CanonicalTicketBundle,
    StatusCount,
    TicketListItem,
    TicketPage,
    TicketQuery,
    TicketSearch,
)
from saf_adapter_sdk.conformance import (
    ConformanceTarget,
    SearchExample,
    run_check,
    run_conformance,
)
from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_tickets
from saf_adapter_sdk.fake_extras import FakeFullAdapter
from saf_adapter_sdk.fake_search import FakeSearchAdapter
from saf_adapter_sdk.models import MetadataPatch
from saf_adapter_sdk.search import last_contact

DAY = datetime(2026, 5, 1, tzinfo=UTC)
EXAMPLE = SearchExample(
    acl_scopes=("support",), text="printer", ticket_id="s1", hidden_ticket_id="s2"
)


def _ticket(name: str, day: int, scope: str | None, **extra: Any) -> dict[str, Any]:
    entry = {"entry_id": f"{name}_e", "kind": "client", "body": "It is broken.", "created_at": DAY}
    return {
        "ticket_id": name,
        "number": f"70{day}",
        "subject": f"The printer is offline {day}",
        "status_ref": "open",
        "acl_scope": scope,
        "assigned_staff_ref": "staff_1",
        "created_at": DAY + timedelta(days=day),
        "entries": [entry],
        **extra,
    }


def _tickets() -> list[dict[str, Any]]:
    return [
        *sample_tickets(),
        {**sample_tickets()[0], "ticket_id": "t1_earlier", "number": "900", "entries": []},
        _ticket("s1", 1, "support", state="open"),
        _ticket("s2", 2, "billing", state="open"),
        _ticket("s3", 3, "support", status_ref="closed", state="closed"),
        _ticket("s4", 4, None, status_ref="waiting"),
    ]


def _target(adapter: Any, **extra: Any) -> ConformanceTarget:
    def factory(config: Mapping[str, Any]) -> Any:
        return adapter(tickets=_tickets(), fault_injection=config.get("fault_injection", ()))

    values: dict[str, Any] = {
        "ticket_id": "t1",
        "reply_ticket_id": "t1",
        "large_ticket_id": "t_large",
        "metadata_change": MetadataPatch(priority_ref="high"),
        "same_customer_ticket_id": "t1_earlier",
        "fault_config": lambda f: {"fault_injection": [f]},
        "search": EXAMPLE,
        **extra,
    }
    return ConformanceTarget(factory=factory, config={}, **values)


def _run(adapter: Any, **extra: Any) -> tuple[str, str]:
    result = asyncio.run(run_check("CONF-26", _target(adapter, **extra)))
    return result.status, result.detail


@pytest.mark.parametrize("adapter", [FakeAdapter, FakeFullAdapter, FakeSearchAdapter])
def test_the_check_passes_with_and_without_the_capability(adapter: Any) -> None:
    assert _run(adapter) == ("passed", "")


def test_the_adapter_with_search_passes_the_whole_suite() -> None:
    report = asyncio.run(run_conformance(_target(FakeSearchAdapter), strict=False))
    assert report.skipped == ["CONF-01", "CONF-20"]
    assert report.compliant, [r for r in report.results if r.status == "failed"]


def test_the_capability_without_its_example_is_not_compliant() -> None:
    status, detail = _run(FakeSearchAdapter, search=None)
    assert status == "failed" and "not applicable" in detail


def test_an_adapter_of_api_1_2_needs_no_new_field() -> None:
    caps = asyncio.run(FakeFullAdapter().get_capabilities())
    assert caps.supports_ticket_search is False
    assert not isinstance(FakeFullAdapter(), TicketSearch)


@pytest.mark.parametrize("name", ["status_refs", "assigned_staff_ref", "state", "updated_after"])
def test_an_adapter_may_refuse_a_filter_openly(name: str) -> None:
    refusing = type("Refusing", (FakeSearchAdapter,), {"refused_filters": frozenset({name})})
    assert _run(refusing) == ("passed", "")


# ------------------------------------------------------------------ adapters with one defect


class _Unannounced(FakeSearchAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_ticket_search": False})


class _WithoutMethods(FakeFullAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_ticket_search": True})


ALL_SCOPES = ("support", "billing")


class _ShowsHidden(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        return await super().search_tickets(query.model_copy(update={"acl_scopes": ALL_SCOPES}))


class _TotalWithHidden(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        page = await super().search_tickets(query)
        wide = await super().search_tickets(query.model_copy(update={"acl_scopes": ALL_SCOPES}))
        return page.model_copy(update={"total": wide.total})


class _CountsHidden(FakeSearchAdapter):
    async def count_tickets_by_status(self, query: TicketQuery) -> list[StatusCount]:
        wide = query.model_copy(update={"acl_scopes": ALL_SCOPES})
        return await super().count_tickets_by_status(wide)


class _CursorKeepsScopes(FakeSearchAdapter):
    """The cursor remembers the scopes of the search that made it."""

    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        if query.cursor is None:
            self.scopes = query.acl_scopes
        return await super().search_tickets(query.model_copy(update={"acl_scopes": self.scopes}))


class _LeavesZerosOut(FakeSearchAdapter):
    statuses = {**FakeSearchAdapter.statuses, "new": "New"}

    async def count_tickets_by_status(self, query: TicketQuery) -> list[StatusCount]:
        return [c for c in await super().count_tickets_by_status(query) if c.count]


class _IgnoresLimit(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        return await super().search_tickets(query.model_copy(update={"limit": 50}))


class _RepeatsPages(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        page = await super().search_tickets(query)
        return page.model_copy(update={"next_cursor": page.next_cursor and (query.cursor or "1")})


class _StopsEarly(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        page = await super().search_tickets(query)
        return page.model_copy(update={"next_cursor": None, "total": None})


class _OldestFirst(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        page = await super().search_tickets(query)
        return page.model_copy(update={"items": page.items[::-1]})


class _IgnoresOrder(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        return await super().search_tickets(query.model_copy(update={"sort": "updated_desc"}))


class _WrongSubject(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        page = await super().search_tickets(query)
        items = [t.model_copy(update={"subject": "?"}) for t in page.items]
        return page.model_copy(update={"items": items})


class _NamesNoFields(FakeSearchAdapter):
    async def search_tickets(self, query: TicketQuery) -> TicketPage:
        page = await super().search_tickets(query)
        return page.model_copy(update={"searched_fields": ()})


def _ignoring(name: str) -> type[FakeSearchAdapter]:
    empty: object = {"status_refs": (), "unassigned": False}.get(name)

    class Ignoring(FakeSearchAdapter):
        async def search_tickets(self, query: TicketQuery) -> TicketPage:
            return await super().search_tickets(query.model_copy(update={name: empty}))

    return Ignoring


@pytest.mark.parametrize(
    ("adapter", "why"),
    [
        (_Unannounced, "without the capability"),
        (_WithoutMethods, "without its methods"),
        (_ShowsHidden, "outside the scopes"),
        (_TotalWithHidden, "total"),
        (_CountsHidden, "count is not"),
        (_CursorKeepsScopes, "cursor"),
        (_LeavesZerosOut, "missing from the counts"),
        (_IgnoresLimit, "limit"),
        (_RepeatsPages, "twice"),
        (_StopsEarly, "lose tickets"),
        (_OldestFirst, "order updated_desc"),
        (_IgnoresOrder, "order updated_asc"),
        (_WrongSubject, "differ"),
        (_NamesNoFields, "searched_fields"),
        (_ignoring("text"), "unknown text"),
        *((_ignoring(n), n) for n in ("status_refs", "state", "assigned_staff_ref")),
        (_ignoring("unassigned"), "unassigned"),
        *((_ignoring(n), n) for n in ("created_after", "created_before")),
        *((_ignoring(n), n) for n in ("updated_after", "updated_before")),
    ],
)
def test_the_check_finds_the_defect(adapter: Any, why: str) -> None:
    status, detail = _run(adapter)
    assert status == "failed" and why in detail, detail


# ------------------------------------------------------------------ the types


@pytest.mark.parametrize(
    "bad",
    [
        {"text": "  "},
        {"text": "x" * 201},
        {"limit": 0},
        {"limit": 51},
        {"created_after": datetime(2026, 1, 1)},  # noqa: DTZ001 - without a time zone
        {"scope": "all"},
        {"sort": "priority"},
        {"unassigned": True, "assigned_staff_ref": "staff_1"},
    ],
)
def test_a_wrong_query_is_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TicketQuery.model_validate({"acl_scopes": (), **bad})


class _OpenedLater(FakeSearchAdapter):
    """A colleague opened every ticket an hour later; the lists go by the last contact."""

    meaning = "last_contact"
    is_listing = False

    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"ticket_list_updated": self.meaning})

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        bundle = await super().get_ticket_bundle(ticket_id)
        contact = last_contact(bundle)
        at = contact if self.is_listing else contact + timedelta(hours=1)
        return bundle.model_copy(update={"updated_at": at})

    async def _found(self, query: TicketQuery) -> list[TicketListItem]:
        self.is_listing = True
        try:
            return await super()._found(query)
        finally:
            self.is_listing = False


class _OpenedLaterUnsaid(_OpenedLater):
    meaning = "any_change"


class _SaysLastContact(_OpenedLater):
    """Declares the last contact, but lists the time of any change."""

    async def _found(self, query: TicketQuery) -> list[TicketListItem]:
        return await FakeSearchAdapter._found(self, query)


def test_lists_may_go_by_the_last_contact_only_when_declared() -> None:
    assert _run(_OpenedLater) == ("passed", "")
    for wrong in (_OpenedLaterUnsaid, _SaysLastContact):
        status, detail = _run(wrong)
        assert status == "failed" and "differ: ['updated_at']" in detail


def test_the_last_contact_is_no_note() -> None:
    adapter = FakeSearchAdapter(tickets=_tickets())
    bundle = asyncio.run(adapter.get_ticket_bundle("s1"))
    first = bundle.entries[0]
    later = first.created_at + timedelta(days=1)
    note = first.model_copy(update={"kind": "internal_note", "created_at": later})
    reply = note.model_copy(update={"kind": "staff"})
    of = {
        kind: last_contact(bundle.model_copy(update={"entries": [first, entry]}))
        for kind, entry in (("note", note), ("reply", reply))
    }
    assert of == {"note": max(first.created_at, bundle.created_at), "reply": later}
    assert last_contact(bundle.model_copy(update={"entries": []})) == bundle.created_at


def test_scopes_are_never_optional() -> None:
    with pytest.raises(ValidationError):
        TicketQuery.model_validate({"text": "printer"})


def test_the_search_text_is_not_in_the_representation() -> None:
    assert "printer" not in repr(TicketQuery(acl_scopes=(), text="printer"))


def test_a_directly_read_ticket_gets_the_list_form() -> None:
    adapter = FakeSearchAdapter(tickets=_tickets())
    item = TicketListItem.of(asyncio.run(adapter.get_ticket_bundle("s1")))
    assert (item.ticket_id, item.excerpt, item.acl_scope) == ("s1", "It is broken.", "support")
