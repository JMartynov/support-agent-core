"""``FakeReplyAdapter`` with every optional part of adapter API 1.2, for tests.

This helpdesk cannot keep the degree sign or characters above U+FFFF. Extra one-shot fault:
``change_timeout_after_commit``.
"""

from __future__ import annotations

from typing import Any, ClassVar

from .capabilities import AdapterCapabilities, MetadataField
from .characters import CharacterRanges, unstorable_in
from .errors import StaleContextError, WriteTimeoutUnknownOutcome
from .fake_replies import FakeReplyAdapter
from .finder import TicketSummary
from .metadata_changes import (
    ChangeDisplay,
    ChangeNotPossibleError,
    FieldChange,
    MetadataChangeRequest,
    MetadataPlan,
    StillAllowed,
)
from .models import CanonicalTicketBundle, MetadataPatch, WriteResult
from .replies import ReplyNotPossibleError, ReplyRef, ReplyRequest
from .search import is_visible

APPLY_FIELDS: frozenset[MetadataField] = frozenset(
    {"status_ref", "priority_ref", "group_ref", "assigned_staff_ref", "assigned_team_ref"}
)


class FakeFullAdapter(FakeReplyAdapter):
    apply_fields: frozenset[MetadataField] = APPLY_FIELDS
    changes_are_test = True
    system_id = "fake_1"
    staff_names: ClassVar[dict[str, str]] = {"staff_5": "Sam Example"}
    unstorable: CharacterRanges = ((0xB0, 0xB0), (0x10000, 0x10FFFF))

    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(
            update={
                "metadata_apply_fields": self.apply_fields,
                "unstorable_characters": self.unstorable,
                "supports_ticket_finder": True,
            }
        )

    # ------------------------------------------------------------------ characters
    def _kept(self, text: str) -> str:
        for character in unstorable_in(text, self.unstorable):
            text = text.replace(character, "?")
        return text

    async def send_customer_reply(
        self, request: ReplyRequest, still_allowed: StillAllowed | None = None
    ) -> ReplyRef:
        if unstorable_in(request.text, self.unstorable):
            raise ReplyNotPossibleError("text_not_storable")
        return await super().send_customer_reply(request, still_allowed)

    # ------------------------------------------------------------------ approved field changes
    async def plan_metadata_change(self, ticket_id: str, patch: MetadataPatch) -> MetadataPlan:
        ticket = self._ticket(ticket_id)
        wanted: dict[str, Any] = patch.model_dump(exclude_none=True)
        changes = tuple(
            FieldChange.model_validate(
                {"field": name, "old_value": ticket.raw.get(name), "new_value": value}
            )
            for name, value in wanted.items()
            if name in self.apply_fields and ticket.raw.get(name) != value
        )
        return MetadataPlan(
            ticket_id=ticket_id,
            version_token=str(ticket.version),
            changes=changes,
            refused=tuple(
                f"field_not_enabled:{name}" for name in wanted if name not in self.apply_fields
            ),
        )

    async def describe_metadata_change(
        self, ticket_id: str, changes: tuple[FieldChange, ...]
    ) -> ChangeDisplay:
        ids = {
            value
            for change in changes
            if change.field == "assigned_staff_ref"
            for value in (change.old_value, change.new_value)
            if value
        }
        return ChangeDisplay(
            is_test_target=self.changes_are_test,
            test_target_basis="test_system:fake" if self.changes_are_test else None,
            system="fake helpdesk",
            system_id=self.system_id,
            status_states={"open": "open", "closed": "closed"},
            staff_names={i: self.staff_names[i] for i in ids if i in self.staff_names},
        )

    async def apply_metadata_change(
        self, request: MetadataChangeRequest, still_allowed: StillAllowed | None = None
    ) -> WriteResult:
        ticket = self._ticket(request.ticket_id)
        self._check_version(ticket, request.expected_version)
        self._require_old_values(request)
        self._require_declared(request)
        self._require_in_time(request)
        if request.test_only and not self.changes_are_test:
            raise ChangeNotPossibleError("not_a_test_target")
        if still_allowed is not None:
            still_allowed()
        self.post_calls += 1
        ticket.raw.update({change.field: change.new_value for change in request.changes})
        self._bump(ticket)
        if self._take_fault("change_timeout_after_commit"):
            raise WriteTimeoutUnknownOutcome(request.correlation_id)
        return WriteResult(
            ok=True,
            ticket_id=request.ticket_id,
            correlation_id=request.correlation_id,
            new_version=str(ticket.version),
        )

    def _require_declared(self, request: MetadataChangeRequest) -> None:
        unknown = [c.field for c in request.changes if c.field not in self.apply_fields]
        if unknown:
            raise ChangeNotPossibleError(*(f"field_not_enabled:{name}" for name in unknown))

    def _require_old_values(self, request: MetadataChangeRequest) -> None:
        ticket = self._ticket(request.ticket_id)
        if any(ticket.raw.get(c.field) != c.old_value for c in request.changes):
            raise StaleContextError(request.expected_version, str(ticket.version))

    def _require_in_time(self, request: MetadataChangeRequest) -> None:
        if self.now() >= request.not_after:
            raise ChangeNotPossibleError("approval_expired")

    # ------------------------------------------------------------------ finder
    async def find_ticket_id(self, number: str) -> str | None:
        found = [tid for tid, t in self._tickets.items() if t.raw.get("number") == number]
        return found[0] if len(found) == 1 else None

    async def list_customer_tickets(
        self, ticket_id: str, limit: int = 10, *, acl_scopes: tuple[str, ...] | None = None
    ) -> list[TicketSummary]:
        own = await self.get_ticket_bundle(ticket_id)
        others = [await self.get_ticket_bundle(tid) for tid in self._tickets if tid != ticket_id]
        found = [
            TicketSummary.of(other, same_customer=_same(own, other, "requester_ref"))
            for other in others
            if _same(own, other, "requester_ref") or _same(own, other, "organization_ref")
        ]
        if acl_scopes is not None:
            found = [t for t in found if is_visible(t.acl_scope, acl_scopes)]
        found.sort(key=lambda t: (t.same_customer, t.created_at), reverse=True)
        return found[:limit]


def _same(one: CanonicalTicketBundle, other: CanonicalTicketBundle, name: str) -> bool:
    return getattr(one, name) is not None and getattr(one, name) == getattr(other, name)
