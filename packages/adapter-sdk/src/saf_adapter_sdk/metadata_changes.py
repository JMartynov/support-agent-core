"""Optional port (API 1.2): field changes that a person approved, such as a hand-over or closing.

An adapter that names fields in ``AdapterCapabilities.metadata_apply_fields`` also implements
:class:`MetadataChangeAdapter`. The approval is bound to the ticket version and to the exact old and
new values, as for customer replies (ADR-013). ``update_metadata`` knows neither the old values nor
the end of the approval, so an approved change never goes through it.

Rules for implementations:

- ``plan_metadata_change`` only reads. ``changes`` leaves out fields that already have the value;
  ``refused`` says what the helpdesk or the configuration would refuse now, as short labels. A field
  outside ``metadata_apply_fields`` is ``field_not_enabled:<field>`` there, and is never applied.
- ``apply_metadata_change`` compares version and old values (``StaleContextError``), checks every
  change before the first one is made (``ChangeNotPossibleError``), compares ``not_after`` with the
  clock directly before writing (``ChangeNotPossibleError("approval_expired")``), and writes once.
- ``still_allowed`` (API 2.1) is called directly before the write, after every wait and check. What
  it raises goes to the caller unchanged, and nothing is written.
- Errors after the write began are ``WriteTimeoutUnknownOutcome`` or ``SilentWriteFailureError``.
  The caller plans the same patch again: no ``changes`` means done. It never repeats blindly.
- A status that deletes a ticket is always refused.
- ``describe_metadata_change`` only reads. It names people only if the credentials in use may see
  them; the core refuses to assign a person without a name.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field, model_validator

from .capabilities import MetadataField
from .errors import ValidationAdapterError
from .models import AwareDatetime, Canonical, MetadataPatch, WriteResult

METADATA_CHANGE_METHODS: tuple[str, ...] = ("plan_metadata_change", "apply_metadata_change")


class ChangeNotPossibleError(ValidationAdapterError):
    """Refused before writing; nothing was changed. ``reasons`` are short labels (``locked``,
    ``open_tasks``, ``required_field_missing``, ``field_not_enabled:<field>``,
    ``approval_expired`` ...)."""

    def __init__(self, *reasons: str) -> None:
        super().__init__(f"the change is not possible: {', '.join(reasons)}")
        self.reasons = reasons


class FieldChange(Canonical):
    field: MetadataField
    old_value: str | None = None
    new_value: str


class MetadataPlan(Canonical):
    ticket_id: str
    version_token: str
    changes: tuple[FieldChange, ...] = ()
    refused: tuple[str, ...] = ()


class ChangeDisplay(Canonical):
    """API 2.1: what a person needs to know before approving. Read only in the approver's process;
    never logged, stored or given to a model."""

    #: ``True`` only for the adapter's own emulator or a proven test system.
    is_test_target: bool = False
    #: Why, as a short label for the audit trail.
    test_target_basis: str | None = None
    #: Which helpdesk the change goes to.
    system: str | None = None
    #: The id of that installation or portal, asked for now. It never changes; an approval is bound
    #: to it. Without it nothing can be approved.
    system_id: str | None = None
    #: Whether the present and the new status mean open or closed, by status id.
    status_states: dict[str, Literal["open", "closed"]] = Field(default_factory=dict)
    #: Names of the present and the new person, by id.
    staff_names: dict[str, str] = Field(default_factory=dict, exclude=True, repr=False)


#: API 2.1: raises if the change may no longer be made (the emergency switch, the time).
StillAllowed = Callable[[], None]


class MetadataChangeRequest(Canonical):
    ticket_id: str
    changes: tuple[FieldChange, ...] = Field(min_length=1)
    expected_version: str
    correlation_id: str
    #: The approval ends here.
    not_after: AwareDatetime
    #: API 2.1: refuse (``not_a_test_target``) unless this is a test target now.
    test_only: bool = False

    @model_validator(mode="after")
    def _one_change_per_field(self) -> MetadataChangeRequest:
        if len({change.field for change in self.changes}) != len(self.changes):
            raise ValueError("a field is changed twice")
        return self


@runtime_checkable
class MetadataChangeAdapter(Protocol):
    async def plan_metadata_change(self, ticket_id: str, patch: MetadataPatch) -> MetadataPlan: ...

    async def apply_metadata_change(
        self, request: MetadataChangeRequest, still_allowed: StillAllowed | None = None
    ) -> WriteResult: ...


@runtime_checkable
class MetadataChangeDisplay(Protocol):
    """API 2.1. Without it no person can approve a change, so nothing is applied."""

    async def describe_metadata_change(
        self, ticket_id: str, changes: tuple[FieldChange, ...]
    ) -> ChangeDisplay: ...
