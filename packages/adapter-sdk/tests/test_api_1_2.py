"""Adapter API 1.2: optional additions; CONF-22 ... CONF-25 must find adapters that break them."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pytest
from pydantic import ValidationError
from saf_adapter_sdk import (
    AdapterCapabilities,
    CanonicalTicketBundle,
    CapabilityNotSupportedError,
    ChangeBatch,
    ChangeNotPossibleError,
    FieldChange,
    MetadataChangeAdapter,
    MetadataChangeRequest,
    MetadataPatch,
    MetadataPlan,
    RelatedTicket,
    ReplyRef,
    ReplyRequest,
    StillAllowed,
    TicketFinder,
    TicketSummary,
    WriteResult,
    WriteTimeoutUnknownOutcome,
    is_visible,
    unstorable_in,
)
from saf_adapter_sdk.conformance import ConformanceTarget, run_check, run_conformance
from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_tickets
from saf_adapter_sdk.fake_extras import APPLY_FIELDS, FakeFullAdapter
from saf_adapter_sdk.models import MAX_RELATED
from saf_adapter_sdk.trimming import MAX_OUTPUT_TOKENS, TRIMMED_RELATED, bundle_tokens, trim_bundle

CHECKS = ("CONF-22", "CONF-23", "CONF-24", "CONF-25")
CHANGE = MetadataPatch(priority_ref="high", assigned_team_ref="level_2")
SAME_CUSTOMER = "t1_earlier"


def _tickets() -> list[dict[str, Any]]:
    """The sample tickets, an earlier one of the customer of ``t1`` and one of a colleague."""
    first = sample_tickets()[0]
    earlier = {**first, "ticket_id": SAME_CUSTOMER, "number": "900", "entries": []}
    earlier["acl_scope"] = "support"
    colleague = {**earlier, "ticket_id": "t1_colleague", "number": "901", "requester_ref": "c_9"}
    colleague["acl_scope"] = "board"
    return [*sample_tickets(), earlier, colleague]


def _target(adapter: Any, **extra: Any) -> ConformanceTarget:
    def factory(config: Mapping[str, Any]) -> Any:
        return adapter(tickets=_tickets(), fault_injection=config.get("fault_injection", ()))

    values: dict[str, Any] = {
        "ticket_id": "t1",
        "reply_ticket_id": "t1",
        "large_ticket_id": "t_large",
        "metadata_change": CHANGE,
        "same_customer_ticket_id": SAME_CUSTOMER,
        "fault_config": lambda f: {"fault_injection": [f]},
        **extra,
    }
    return ConformanceTarget(factory=factory, config={}, **values)


def _run(adapter: Any, check_id: str, **extra: Any) -> tuple[str, str]:
    result = asyncio.run(run_check(check_id, _target(adapter, **extra)))
    return result.status, result.detail


@pytest.mark.parametrize("check_id", CHECKS)
@pytest.mark.parametrize("adapter", [FakeAdapter, FakeFullAdapter])
def test_checks_pass_with_and_without_the_capabilities(adapter: Any, check_id: str) -> None:
    assert _run(adapter, check_id) == ("passed", "")


def test_the_full_adapter_passes_the_whole_suite() -> None:
    report = asyncio.run(run_conformance(_target(FakeFullAdapter), strict=False))
    assert report.skipped == ["CONF-01", "CONF-20"]
    assert report.compliant, [r for r in report.results if r.status == "failed"]


def test_an_adapter_of_api_1_1_needs_no_new_field() -> None:
    caps = asyncio.run(FakeAdapter().get_capabilities())
    assert (caps.metadata_apply_fields, caps.unstorable_characters) == (frozenset(), ())
    assert caps.supports_ticket_finder is False
    assert not isinstance(FakeAdapter(), TicketFinder | MetadataChangeAdapter)
    bundle = asyncio.run(FakeAdapter(tickets=sample_tickets()).get_ticket_bundle("t1"))
    optional = (bundle.state, bundle.due_at, bundle.assigned_team_ref, bundle.related)
    assert optional == (None, None, None, [])


@pytest.mark.parametrize(
    ("check_id", "missing"),
    [("CONF-24", "metadata_change"), ("CONF-25", "same_customer_ticket_id")],
)
def test_a_capability_without_its_example_is_not_compliant(check_id: str, missing: str) -> None:
    status, detail = _run(FakeFullAdapter, check_id, **{missing: None})
    assert status == "failed" and "not applicable" in detail


# ------------------------------------------------------------------ adapters with one defect


class _ForgetsNotes(FakeAdapter):
    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        batch = await super().pull_changes(cursor)
        kept = [i for i in batch.items if i.version_token == "1"]  # noqa: S105 - a version
        return batch.model_copy(update={"items": kept})


class _EndsWithoutCursor(FakeAdapter):
    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        batch = await super().pull_changes(cursor)
        return batch if batch.has_more else batch.model_copy(update={"next_cursor": None})


class _LosesCursorWhenIdle(FakeAdapter):
    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        batch = await super().pull_changes(cursor)
        return batch if batch.items else batch.model_copy(update={"next_cursor": None})


class _HidesReplacement(FakeFullAdapter):
    async def add_internal_note(self, *args: Any, **kwargs: Any) -> WriteResult:
        result = await super().add_internal_note(*args, **kwargs)
        return result.model_copy(update={"text_changed": False})


class _CutsText(FakeFullAdapter):
    def _kept(self, text: str) -> str:
        found = unstorable_in(text, self.unstorable)
        return text if not found else text[: text.index(found[0])]


class _DeclaresNothing(FakeFullAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"unstorable_characters": ()})


class _SendsReplacedReply(FakeFullAdapter):
    async def send_customer_reply(
        self, request: ReplyRequest, still_allowed: StillAllowed | None = None
    ) -> ReplyRef:
        text = self._kept(request.text)
        return await super().send_customer_reply(
            request.model_copy(update={"text": text}), still_allowed
        )


class ChangesWithoutApproval(FakeAdapter):
    """Applies ``update_metadata``, as every connector could before API 2.5."""

    async def update_metadata(
        self,
        ticket_id: str,
        patch: MetadataPatch,
        correlation_id: str,
        expected_version: str | None = None,
        mode: Literal["dry_run", "apply"] = "dry_run",
    ) -> WriteResult:
        planned = await super().update_metadata(ticket_id, patch, correlation_id, expected_version)
        if mode == "dry_run":
            return planned
        if patch.tags is not None:
            raise CapabilityNotSupportedError("this helpdesk has no tags")
        ticket = self._ticket(ticket_id)
        ticket.raw.update(patch.model_dump(exclude_none=True))
        self._bump(ticket)
        return planned.model_copy(update={"new_version": str(ticket.version), "dry_run": False})


class _IgnoresTeam(ChangesWithoutApproval):
    async def update_metadata(
        self, ticket_id: str, patch: MetadataPatch, *args: Any, **kwargs: Any
    ) -> WriteResult:
        known = patch.model_copy(update={"assigned_team_ref": None, "tags": None})
        return await super().update_metadata(ticket_id, known, *args, **kwargs)


def _ignores(name: str) -> type[FakeAdapter]:
    class Ignores(ChangesWithoutApproval):
        async def update_metadata(
            self, ticket_id: str, patch: MetadataPatch, *args: Any, **kwargs: Any
        ) -> WriteResult:
            known = patch.model_copy(update={name: None})
            return await super().update_metadata(ticket_id, known, *args, **kwargs)

    return Ignores


class _PriorityOnly(FakeFullAdapter):
    apply_fields = frozenset({"priority_ref"})


class _AppliesMoreThanDeclared(FakeFullAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"metadata_apply_fields": frozenset({"priority_ref"})})


class _PlanHidesTheRefusal(_PriorityOnly):
    async def plan_metadata_change(self, ticket_id: str, patch: MetadataPatch) -> MetadataPlan:
        plan = await super().plan_metadata_change(ticket_id, patch)
        return plan.model_copy(update={"refused": ()})


class _AppliesUndeclaredFields(_PriorityOnly):
    def _require_declared(self, request: MetadataChangeRequest) -> None:
        return None


class _PlanWrites(FakeFullAdapter):
    async def plan_metadata_change(self, ticket_id: str, patch: MetadataPatch) -> MetadataPlan:
        plan = await super().plan_metadata_change(ticket_id, patch)
        self._bump(self._ticket(ticket_id))
        return plan


class _IgnoresOldValues(FakeFullAdapter):
    def _require_old_values(self, request: MetadataChangeRequest) -> None:
        return None


class _IgnoresDeadline(FakeFullAdapter):
    def _require_in_time(self, request: MetadataChangeRequest) -> None:
        return None


class _IgnoresVersion(FakeFullAdapter):
    def _check_version(self, t: Any, expected_version: str | None) -> None:
        return None


class _HistoryWithSelf(FakeFullAdapter):
    async def list_customer_tickets(
        self, ticket_id: str, limit: int = 10, **more: Any
    ) -> list[TicketSummary]:
        own = await self.get_ticket_bundle(ticket_id)
        found = await super().list_customer_tickets(ticket_id, limit, **more)
        return [TicketSummary.of(own, same_customer=True), *found][:limit]


class _ListsEverything(FakeFullAdapter):
    async def list_customer_tickets(
        self, ticket_id: str, limit: int = 10, **more: Any
    ) -> list[TicketSummary]:
        await self.get_ticket_bundle(ticket_id)
        others = [await self.get_ticket_bundle(t) for t in self._tickets if t != ticket_id]
        return [TicketSummary.of(t, same_customer=True) for t in others][:limit]


class _ListsNothing(FakeFullAdapter):
    async def list_customer_tickets(
        self, ticket_id: str, limit: int = 10, **more: Any
    ) -> list[TicketSummary]:
        await self.get_ticket_bundle(ticket_id)
        return []


class _CallsColleaguesTheCustomer(FakeFullAdapter):
    async def list_customer_tickets(
        self, ticket_id: str, limit: int = 10, **more: Any
    ) -> list[TicketSummary]:
        found = await super().list_customer_tickets(ticket_id, limit, **more)
        return [t.model_copy(update={"same_customer": True}) for t in found]


class _CutsBeforeTheScopes(FakeFullAdapter):
    async def list_customer_tickets(
        self, ticket_id: str, limit: int = 10, **more: Any
    ) -> list[TicketSummary]:
        found = await super().list_customer_tickets(ticket_id, limit)
        scopes = more.get("acl_scopes")
        return [t for t in found if scopes is None or is_visible(t.acl_scope, scopes)]


class _GuessesNumber(FakeFullAdapter):
    async def find_ticket_id(self, number: str) -> str | None:
        return await super().find_ticket_id(number) or "t1"


class _FinderUnannounced(FakeFullAdapter):
    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_ticket_finder": False})


@pytest.mark.parametrize(
    ("adapter", "check_id", "detail"),
    [
        (_ForgetsNotes, "CONF-22", "missing from the changes"),
        (_EndsWithoutCursor, "CONF-22", "no cursor"),
        (_LosesCursorWhenIdle, "CONF-22", "no cursor"),
        (_HidesReplacement, "CONF-23", "not reported"),
        (_CutsText, "CONF-23", "cut"),
        (_DeclaresNothing, "CONF-23", "not declared"),
        (_SendsReplacedReply, "CONF-23", "reply"),
        (_IgnoresTeam, "CONF-24", "ignored"),
        *[(_ignores(name), "CONF-24", f"ignored {name}") for name in sorted(APPLY_FIELDS)],
        (_AppliesMoreThanDeclared, "CONF-24", "does not name"),
        (_PlanHidesTheRefusal, "CONF-24", "does not name"),
        (_AppliesUndeclaredFields, "CONF-24", "outside metadata_apply_fields"),
        (_PlanWrites, "CONF-24", "plan changed the ticket"),
        (_IgnoresOldValues, "CONF-24", "old value"),
        (_IgnoresDeadline, "CONF-24", "after the approval"),
        (_IgnoresVersion, "CONF-24", "older version"),
        (_HistoryWithSelf, "CONF-25", "itself"),
        (_ListsEverything, "CONF-25", "another customer"),
        (_ListsNothing, "CONF-25", "is missing"),
        (_CallsColleaguesTheCustomer, "CONF-25", "another customer"),
        (_CutsBeforeTheScopes, "CONF-25", "before the list is cut"),
        (_GuessesNumber, "CONF-25", "unknown number"),
        (_FinderUnannounced, "CONF-25", "without the capability"),
    ],
)
def test_broken_adapters_are_found(adapter: Any, check_id: str, detail: str) -> None:
    status, text = _run(adapter, check_id)
    assert status == "failed" and detail in text, text


# ------------------------------------------------------------------ values


def test_unstorable_in_names_each_character_once() -> None:
    ranges = ((0x1F600, 0x1F64F), (0xB0, 0xB0))
    text = "25 \u00b0C \U0001f600 \u00b0 ok"
    assert unstorable_in(text, ranges) == ["\u00b0", "\U0001f600"]
    assert unstorable_in("plain", ranges) == []
    assert unstorable_in(text, ()) == []


@pytest.mark.parametrize("bad", [((5, 4),), ((-1, 4),), ((0, 0x110000),)])
def test_ranges_are_checked(bad: Any) -> None:
    caps = asyncio.run(FakeAdapter().get_capabilities()).model_dump()
    with pytest.raises(ValidationError):
        AdapterCapabilities.model_validate({**caps, "unstorable_characters": bad})


def _request(plan: MetadataPlan, **values: Any) -> MetadataChangeRequest:
    fields: dict[str, Any] = {
        "ticket_id": plan.ticket_id,
        "changes": plan.changes,
        "expected_version": plan.version_token,
        "correlation_id": "c1",
        "not_after": datetime.now(UTC) + timedelta(minutes=2),
        **values,
    }
    return MetadataChangeRequest(**fields)


def test_a_change_request_needs_changes_of_different_fields() -> None:
    one = FieldChange(field="status_ref", old_value="open", new_value="closed")
    plan = MetadataPlan(ticket_id="t1", version_token="1", changes=(one,))  # noqa: S106 - a version
    assert _request(plan).changes == (one,)
    for changes in ((), (one, one)):
        with pytest.raises(ValidationError):
            _request(plan, changes=changes)


def test_a_change_without_an_answer_is_settled_by_planning_again() -> None:
    async def run() -> None:
        faults = ["change_timeout_after_commit"]
        a = FakeFullAdapter(tickets=sample_tickets(), fault_injection=faults)
        plan = await a.plan_metadata_change("t1", CHANGE)
        with pytest.raises(WriteTimeoutUnknownOutcome):
            await a.apply_metadata_change(_request(plan))
        assert (await a.plan_metadata_change("t1", CHANGE)).changes == ()

    asyncio.run(run())


def test_related_tickets_and_state_are_limited_values() -> None:
    assert RelatedTicket(ticket_id="t2", relation="merged_into").relation == "merged_into"
    with pytest.raises(ValidationError):
        RelatedTicket.model_validate({"ticket_id": "t2", "relation": "similar"})
    fields = CanonicalTicketBundle.model_fields
    assert not fields["state"].is_required() and not fields["related"].is_required()


def test_an_adapter_with_one_field_passes() -> None:
    change = MetadataPatch(priority_ref="high")
    assert _run(_PriorityOnly, "CONF-24", metadata_change=change) == ("passed", "")


def _with_links(count: int, **values: Any) -> CanonicalTicketBundle:
    links = [{"ticket_id": f"{i:012d}", "relation": "linked"} for i in range(count - 1)]
    related = [*links, {"ticket_id": "parent", "relation": "merged_into"}]
    bundle = asyncio.run(FakeAdapter(tickets=sample_tickets()).get_ticket_bundle("t1"))
    raw = {**bundle.model_dump(), "related": related, **values}
    return CanonicalTicketBundle.model_validate(raw)


def test_the_number_of_related_tickets_is_limited() -> None:
    assert len(_with_links(MAX_RELATED).related) == MAX_RELATED
    with pytest.raises(ValidationError):
        _with_links(MAX_RELATED + 1)


@pytest.mark.parametrize("entries", [True, False])
def test_related_tickets_cannot_push_a_bundle_over_the_cap(entries: bool) -> None:
    fields = {"custom_fields": {"log": "x" * 5000}, "related_omitted": 3}
    whole = _with_links(MAX_RELATED, **fields, **({} if entries else {"entries": []}))
    short = trim_bundle(whole)
    assert bundle_tokens(whole) > MAX_OUTPUT_TOKENS >= bundle_tokens(short)
    assert len(short.related) == TRIMMED_RELATED
    assert short.related[0].relation == "merged_into"
    assert short.related_omitted == 3 + MAX_RELATED - TRIMMED_RELATED
    assert short.untrimmed == whole


def test_an_automatic_answer_is_unknown_unless_the_helpdesk_says_so() -> None:
    bundle = asyncio.run(FakeAdapter(tickets=sample_tickets()).get_ticket_bundle("t1"))
    assert bundle.entries[0].is_auto_reply is None


def test_a_refused_change_names_its_reasons() -> None:
    error = ChangeNotPossibleError("open_tasks", "locked")
    assert error.reasons == ("open_tasks", "locked") and "open_tasks" in str(error)
