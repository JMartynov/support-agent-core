"""Conformance checks of adapter API 1.2: CONF-22 ... CONF-25.

The optional parts follow the pattern of the reply port: an adapter without a capability passes by
not offering the methods, or by refusing them with ``CapabilityNotSupportedError``.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from .capabilities import MetadataField
from .characters import unstorable_in
from .conformance_base import CheckFailed, Status, require, with_adapter
from .errors import (
    AdapterError,
    CapabilityNotSupportedError,
    NotFoundError,
    StaleContextError,
    ValidationAdapterError,
)
from .finder import TicketFinder, TicketSummary
from .metadata_changes import (
    ChangeNotPossibleError,
    FieldChange,
    MetadataChangeAdapter,
    MetadataChangeRequest,
    MetadataPlan,
)
from .models import CanonicalTicketBundle, MetadataPatch
from .protocol import TicketSystemAdapter
from .replies import CustomerReplyAdapter, ReplyNotPossibleError, ReplyRequest
from .search import is_visible

if TYPE_CHECKING:
    from .conformance import ConformanceTarget

MAX_PAGES = 10_000
#: Characters that a helpdesk with an old character set or an emoji filter may lose.
PROBES = "\u00b0\u00ab\u00bb\u00ae\u2116\u2714\u2600\U0001f600\U00020000"
#: The fields of a patch that a bundle shows, and where the directory lists their values.
VISIBLE_FIELDS: dict[MetadataField, str] = {
    "status_ref": "statuses",
    "priority_ref": "priorities",
    "group_ref": "groups",
    "assigned_staff_ref": "staff_access",
    "assigned_team_ref": "teams",
}


def _cid() -> str:
    return f"conf-{uuid.uuid4().hex[:12]}"


def _in(seconds: float) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)


async def _raises(
    call: Callable[[], Awaitable[object]],
    error: type[AdapterError] | tuple[type[AdapterError], ...],
) -> bool:
    try:
        await call()
    except error:
        return True
    return False


# ------------------------------------------------------------------ CONF-22


async def _drain(a: TicketSystemAdapter, cursor: str | None) -> tuple[set[str], str]:
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        batch = await a.pull_changes(cursor)
        seen |= {item.ticket_id for item in batch.items}
        if batch.next_cursor is None:
            raise CheckFailed("pull_changes returned no cursor for the next call")
        cursor = batch.next_cursor
        if not batch.has_more:
            return seen, cursor
    raise CheckFailed("pull_changes did not terminate")


async def conf_22(target: ConformanceTarget) -> Status:
    """The cursor of the last page continues without a gap, also after a call without changes."""

    async def run(a: TicketSystemAdapter) -> None:
        _, cursor = await _drain(a, None)
        _, cursor = await _drain(a, cursor)  # nothing new, or only repeats
        await a.add_internal_note(target.ticket_id, "change after the last page", _cid())
        seen, _ = await _drain(a, cursor)
        require(target.ticket_id in seen, "a later change is missing from the changes")

    await with_adapter(target, run)
    return "passed"


# ------------------------------------------------------------------ CONF-23


async def _note_keeps_or_reports(a: TicketSystemAdapter, ticket_id: str, probe: str) -> None:
    ranges = (await a.get_capabilities()).unstorable_characters
    cid, text = _cid(), f"before {probe} after"
    written = await a.add_internal_note(ticket_id, text, cid)
    entries = (await a.get_ticket_bundle(ticket_id)).entries
    bodies = [e.body for e in entries if e.correlation_id == cid]
    name = f"U+{ord(probe):04X}"
    require(len(bodies) == 1, f"a note with {name} lost its correlation id")
    body = bodies[0]
    require("before" in body and "after" in body, f"the text of a note is cut at {name}")
    if text in body:
        return
    require(bool(unstorable_in(probe, ranges)), f"{name} is lost but not declared as unstorable")
    require(written.text_changed, f"the replacement of {name} is not reported")


async def _reply_is_refused(a: TicketSystemAdapter, ticket_id: str, probe: str) -> None:
    require(isinstance(a, CustomerReplyAdapter), "reply capability without its methods")
    assert isinstance(a, CustomerReplyAdapter)
    port: CustomerReplyAdapter = a
    context = await port.get_reply_context(ticket_id)
    request = ReplyRequest(
        ticket_id=ticket_id,
        thread_ref=context.thread_ref,
        recipient_ref=context.recipient_ref,
        text=f"Conformance {uuid.uuid4().hex} {probe} end",
        after_message_ref=context.after_message_ref,
        expected_version=context.version_token,
        expected_context=context.context_token,
        correlation_id=_cid(),
        not_after=_in(600),
    )
    refused = await _raises(lambda: port.send_customer_reply(request), ReplyNotPossibleError)
    require(refused, "a reply with a character the helpdesk cannot keep was not refused")


async def conf_23(target: ConformanceTarget) -> Status:
    """A character the helpdesk cannot keep is declared; a note reports it, a reply is refused."""
    outcome: list[Status] = ["passed"]

    async def run(a: TicketSystemAdapter) -> None:
        caps = await a.get_capabilities()
        for probe in PROBES:
            await _note_keeps_or_reports(a, target.ticket_id, probe)
        declared = unstorable_in(PROBES, caps.unstorable_characters)
        if not (caps.supports_customer_replies and declared):
            return
        if target.reply_ticket_id is None:
            outcome[0] = "skipped"
            return
        await _reply_is_refused(a, target.reply_ticket_id, declared[0])

    await with_adapter(target, run)
    return outcome[0]


# ------------------------------------------------------------------ CONF-24


async def other_value(
    a: TicketSystemAdapter, name: MetadataField, bundle: CanonicalTicketBundle
) -> str:
    """A value the helpdesk knows, so that only the field itself can be the reason to refuse."""
    listed = getattr(await a.list_directory_and_acl(), VISIBLE_FIELDS[name])
    refs = list(listed) if isinstance(listed, dict) else [item.ref for item in listed]
    return next((ref for ref in refs if ref != getattr(bundle, name)), "conf_other")


async def _changed(a: TicketSystemAdapter, ticket_id: str, patch: MetadataPatch) -> bool:
    """``False``: refused, which is always allowed."""
    try:
        await a.update_metadata(ticket_id, patch, _cid(), mode="apply")
    except (CapabilityNotSupportedError, ValidationAdapterError):
        return False
    return True


async def _nothing_ignored(a: TicketSystemAdapter, ticket_id: str) -> None:
    """``update_metadata`` refuses a field or changes it; success alone would be a wrong answer."""
    for name in VISIBLE_FIELDS:
        value = await other_value(a, name, await a.get_ticket_bundle(ticket_id))
        if await _changed(a, ticket_id, MetadataPatch.model_validate({name: value})):
            shown = getattr(await a.get_ticket_bundle(ticket_id), name)
            require(shown == value, f"update_metadata ignored {name} and reported success")
    # No bundle shows tags, so nobody could see that they were ignored.
    done = await _changed(a, ticket_id, MetadataPatch(tags=["conf"]))
    require(not done, "update_metadata ignored tags or cannot show them, and reported success")


def _change_request(
    plan: MetadataPlan, changes: tuple[FieldChange, ...], valid_sec: float = 600
) -> MetadataChangeRequest:
    return MetadataChangeRequest(
        ticket_id=plan.ticket_id,
        changes=changes,
        expected_version=plan.version_token,
        correlation_id=_cid(),
        not_after=_in(valid_sec),
    )


async def _wrong_approvals_change_nothing(
    a: TicketSystemAdapter, port: MetadataChangeAdapter, plan: MetadataPlan
) -> None:
    late = _change_request(plan, plan.changes, valid_sec=-1)
    refused = await _raises(lambda: port.apply_metadata_change(late), ChangeNotPossibleError)
    require(refused, "a change was made after the approval ended")
    wrong = tuple(c.model_copy(update={"old_value": "conf_other"}) for c in plan.changes)
    other = _change_request(plan, wrong)
    refused = await _raises(lambda: port.apply_metadata_change(other), StaleContextError)
    require(refused, "a change with another old value was made")
    now = await a.get_ticket_version(plan.ticket_id)
    require(now == plan.version_token, "a refused change was made")


async def _approved_change(
    a: TicketSystemAdapter, port: MetadataChangeAdapter, ticket_id: str, patch: MetadataPatch
) -> None:
    wanted = patch.model_dump(exclude_none=True)
    plan = await port.plan_metadata_change(ticket_id, patch)
    require(type(plan) is MetadataPlan, "plan_metadata_change type")
    require({c.field: c.new_value for c in plan.changes} == wanted, "plan and patch differ")
    require(not plan.refused, f"the example change is refused: {plan.refused}")
    now = await a.get_ticket_version(ticket_id)
    require(now == plan.version_token, "a plan changed the ticket")
    await _wrong_approvals_change_nothing(a, port, plan)
    result = await port.apply_metadata_change(_change_request(plan, plan.changes))
    require(result.ok, "the change was not confirmed")
    bundle = await a.get_ticket_bundle(ticket_id)
    require({k: getattr(bundle, k) for k in wanted} == wanted, "the change does not show")
    again = await port.plan_metadata_change(ticket_id, patch)
    require(not again.changes, "a finished change is planned again")
    await _old_version_is_refused(a, port, again, plan.changes)


async def _old_version_is_refused(
    a: TicketSystemAdapter,
    port: MetadataChangeAdapter,
    plan: MetadataPlan,
    made: tuple[FieldChange, ...],
) -> None:
    """The old values are right, only the ticket has moved on since the approval."""
    next_change = tuple(
        FieldChange(field=c.field, old_value=c.new_value, new_value=c.old_value or c.new_value)
        for c in made
    )
    await a.add_internal_note(plan.ticket_id, "another change", _cid())
    stale = _change_request(plan, next_change)
    refused = await _raises(lambda: port.apply_metadata_change(stale), StaleContextError)
    require(refused, "a change for an older version was made")


async def _only_declared_fields(
    a: TicketSystemAdapter, port: MetadataChangeAdapter, ticket_id: str
) -> None:
    declared = (await a.get_capabilities()).metadata_apply_fields
    for name in VISIBLE_FIELDS.keys() - declared:
        bundle = await a.get_ticket_bundle(ticket_id)
        value = await other_value(a, name, bundle)
        plan = await port.plan_metadata_change(
            ticket_id, MetadataPatch.model_validate({name: value})
        )
        require(any(name in label for label in plan.refused), f"a plan does not name {name}")
        change = FieldChange(field=name, old_value=getattr(bundle, name), new_value=value)
        request = _change_request(plan, (change,))
        refused = await _raises(
            lambda request=request: port.apply_metadata_change(request),  # type: ignore[misc]
            (CapabilityNotSupportedError, ChangeNotPossibleError),
        )
        same = await a.get_ticket_version(ticket_id) == bundle.version_token
        require(refused and same, f"{name} was changed outside metadata_apply_fields")


async def _refuses_changes(port: MetadataChangeAdapter, ticket_id: str) -> None:
    """Planning may work while applying is switched off; applying may not."""
    change = FieldChange(field="status_ref", new_value="conf_status")
    plan = MetadataPlan(ticket_id=ticket_id, version_token="conf_version")  # noqa: S106 - a version
    request = _change_request(plan, (change,))
    refused = await _raises(
        lambda: port.apply_metadata_change(request), CapabilityNotSupportedError
    )
    require(refused, "apply_metadata_change worked without the capability")


async def conf_24(target: ConformanceTarget) -> Status:
    """No field is ignored; an approved change is bound to version, old values and time."""
    outcome: list[Status] = ["passed"]

    async def ignored(a: TicketSystemAdapter) -> None:
        await _nothing_ignored(a, target.ticket_id)

    async def changes(a: TicketSystemAdapter) -> None:
        fields = (await a.get_capabilities()).metadata_apply_fields
        port = a if isinstance(a, MetadataChangeAdapter) else None
        require(port is not None or not fields, "metadata_apply_fields without the methods")
        if port is None:
            return
        if not fields:
            await _refuses_changes(port, target.ticket_id)
        elif target.metadata_change is None:
            outcome[0] = "skipped"
        else:
            await _only_declared_fields(a, port, target.ticket_id)
            await _approved_change(a, port, target.ticket_id, target.metadata_change)

    await with_adapter(target, ignored)
    await with_adapter(target, changes)
    return outcome[0]


# ------------------------------------------------------------------ CONF-25


async def _finds(a: TicketSystemAdapter, port: TicketFinder, ticket_id: str) -> None:
    number = (await a.get_ticket_bundle(ticket_id)).number
    if number is not None:
        require(await port.find_ticket_id(number) == ticket_id, "ticket not found by its number")
    require(await port.find_ticket_id("conf-0-unknown") is None, "an unknown number was found")


async def _belongs(
    a: TicketSystemAdapter, own: CanonicalTicketBundle, listed: TicketSummary
) -> bool:
    other = await a.get_ticket_bundle(listed.ticket_id)
    if listed.is_scope_known:
        require(listed.acl_scope == other.acl_scope, "a listed ticket has another acl_scope")
    if listed.same_customer:
        return other.requester_ref is not None and other.requester_ref == own.requester_ref
    same_organisation = other.organization_ref == own.organization_ref
    return (
        own.organization_ref is not None
        and same_organisation
        and other.requester_ref != own.requester_ref
    )


async def _filters_before_cutting(
    a: TicketSystemAdapter, port: TicketFinder, ticket_id: str
) -> None:
    """A ticket outside the scopes must not take the place of a visible one."""
    everything = [t.ticket_id for t in await port.list_customer_tickets(ticket_id, 50)]
    scopes = {t: (await a.get_ticket_bundle(t)).acl_scope for t in everything}
    for asked in [(), *((s,) for s in sorted({s for s in scopes.values() if s is not None}))]:
        visible = [t for t in everything if is_visible(scopes[t], asked)]
        for limit in (1, 50):
            found = await port.list_customer_tickets(ticket_id, limit, acl_scopes=asked)
            require(
                [t.ticket_id for t in found] == visible[:limit],
                "acl_scopes are not applied before the list is cut",
            )


async def _lists(a: TicketSystemAdapter, port: TicketFinder, ticket_id: str, expected: str) -> None:
    own = await a.get_ticket_bundle(ticket_id)
    found = await port.list_customer_tickets(ticket_id)
    require(all(type(t) is TicketSummary for t in found), "list_customer_tickets type")
    ids = [t.ticket_id for t in found]
    require(ticket_id not in ids, "a ticket is listed as related to itself")
    for listed in found:
        fits = await _belongs(a, own, listed)
        require(fits, "a ticket of another customer is listed, or same_customer is wrong")
    require(expected in ids, "a ticket of the same customer is missing")
    require(len(await port.list_customer_tickets(ticket_id, 1)) == 1, "the limit is ignored")
    await _filters_before_cutting(a, port, ticket_id)
    missing = await _raises(
        lambda: port.list_customer_tickets("conf_missing_ticket"), NotFoundError
    )
    require(missing, "a missing ticket did not raise NotFoundError")


async def conf_25(target: ConformanceTarget) -> Status:
    """A ticket is found by its number without guessing; its customer's other tickets are listed."""
    outcome: list[Status] = ["passed"]

    async def run(a: TicketSystemAdapter) -> None:
        supported = (await a.get_capabilities()).supports_ticket_finder
        port = a if isinstance(a, TicketFinder) else None
        require(port is not None or not supported, "finder capability without its methods")
        if port is None:
            return
        if not supported:
            refused = await _raises(
                lambda: port.find_ticket_id("conf-0-unknown"), CapabilityNotSupportedError
            )
            require(refused, "a finder method worked without the capability")
            return
        await _finds(a, port, target.ticket_id)
        if target.same_customer_ticket_id is None:
            outcome[0] = "skipped"
            return
        await _lists(a, port, target.ticket_id, target.same_customer_ticket_id)

    await with_adapter(target, run)
    return outcome[0]
