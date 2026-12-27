"""Canonical allowlist DTOs (T-04 FR-04-03, docs/adapter-interface.md section 4).

Every model ignores unknown fields (``extra="ignore"``) and is frozen, so whatever a helpdesk
returns beyond the allowlist (``DEBUG_BLOB``, ``CUST_IBAN`` ...) is dropped at the boundary.
IDs are opaque strings; timestamps are timezone-aware UTC.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

_SURROGATE = re.compile("[\ud800-\udfff]")


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")
    return value


AwareDatetime = Annotated[datetime, AfterValidator(_aware)]


def storable(value: Any) -> Any:
    """``value`` with every lone surrogate in its strings replaced by U+FFFD: such a character
    cannot be stored, hashed or sent as UTF-8, so it would make a whole ticket unreadable."""
    if isinstance(value, str):
        if _SURROGATE.search(value) is None:
            return value
        return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, dict):
        return {storable(key): storable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [storable(item) for item in value]
    return value


#: Names of API 1.x and what they are called since API 2.0.
RENAMED_FIELDS = (
    ("department_ref", "group_ref"),
    ("departments", "groups"),
    ("topic_ref", "category_ref"),
    ("topics", "categories"),
    ("category_ref", "knowledge_category_ref"),
    ("company_ref", "organization_ref"),
    ("sla_plans", "slas"),
    ("open_deal_refs", "open_sales_refs"),
    ("supports_customer_graph", "supports_customer_context"),
)
#: The same for the keys of ``CanonicalCustomerContext.facts``.
RENAMED_FACTS = (("discovery_call_candidate", "sales_follow_up_candidate"),)


def refuse_old_names(data: object, fields: Collection[str]) -> object:
    """Unknown fields are ignored, so a value under its old name would be lost without a word.
    A name is old for a model that has the new one and not the old one."""
    renamed = {old: new for old, new in RENAMED_FIELDS if new in fields}
    used = data.keys() - set(fields) if isinstance(data, Mapping) else set()
    for old in sorted(renamed.keys() & used):
        raise ValueError(f"{old} is called {renamed[old]} since adapter API 2.0")
    return data


class Canonical(BaseModel):
    """Base of every DTO crossing the adapter boundary."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _storable_text(cls, data: object) -> object:
        return storable(refuse_old_names(data, cls.model_fields))


class ChangedTicket(Canonical):
    ticket_id: str
    updated_at: AwareDatetime
    version_token: str


class ChangeBatch(Canonical):
    items: list[ChangedTicket] = Field(default_factory=list)
    next_cursor: str | None = None
    has_more: bool = False


class CanonicalAttachmentMeta(Canonical):
    attachment_id: str
    filename: str
    mime: str
    size_bytes: int = Field(ge=0)


class CanonicalTimelineEntry(Canonical):
    entry_id: str
    kind: Literal["client", "staff", "internal_note"]
    channel: Literal["email", "chat", "web", "phone", "api", "other"] = "other"
    author_ref: str | None = None
    body: str
    created_at: AwareDatetime
    is_agent_action: bool = False
    correlation_id: str | None = None
    attachment_ids: list[str] = Field(default_factory=list)
    #: API 1.2: written by a machine, such as an out-of-office mail. ``None``: unknown.
    is_auto_reply: bool | None = None
    #: API 2.2: the reference of this message as in ``ReplyRef.message_ref``. ``None``: unknown.
    message_ref: str | None = None


#: Independent of the helpdesk's own status ids.
TicketState = Literal["open", "closed", "archived"]


#: A ticket can have hundreds of links; nobody reads them all.
MAX_RELATED = 100


class RelatedTicket(Canonical):
    """API 1.2. ``merged_into``: this ticket is part of the other one, answers belong there."""

    ticket_id: str
    relation: Literal["merged_into", "merged_from", "linked"]
    #: API 2.1: the number that people see, if it is not the id and the adapter knows it.
    number: str | None = None


class CanonicalTicketBundle(Canonical):
    ticket_id: str
    number: str | None = None
    subject: str
    status_ref: str
    priority_ref: str | None = None
    group_ref: str | None = None
    category_ref: str | None = None
    sla_ref: str | None = None
    is_overdue: bool = False
    assigned_staff_ref: str | None = None
    requester_ref: str | None = None
    organization_ref: str | None = None
    acl_scope: str | None = None
    is_vip: bool = False
    is_legal_or_billing_hold: bool = False
    created_at: AwareDatetime
    updated_at: AwareDatetime
    version_token: str
    entries: list[CanonicalTimelineEntry] = Field(default_factory=list)
    #: Entries left out to fit the size cap (``trim_bundle``): older entries, and agent notes
    #: newer than the newest customer/staff entry (which is always kept).
    older_entries_omitted: int = Field(default=0, ge=0)
    attachments: list[CanonicalAttachmentMeta] = Field(default_factory=list)
    custom_fields: dict[str, str] = Field(default_factory=dict)
    #: API 2.1: which of ``custom_fields`` the customer fills in: name -> readable label. Only these
    #: are shown as the customer's text. A field is not named here if it is internal, or if the
    #: adapter cannot tell.
    customer_field_labels: dict[str, str] = Field(default_factory=dict)
    #: API 1.2, all optional: ``None`` or empty when the helpdesk or the adapter cannot tell.
    state: TicketState | None = None
    due_at: AwareDatetime | None = None
    assigned_team_ref: str | None = None
    #: At most ``MAX_RELATED``; the adapter leaves out the rest and counts it.
    related: list[RelatedTicket] = Field(default_factory=list, max_length=MAX_RELATED)
    related_omitted: int = Field(default=0, ge=0)
    #: API 2.1: the adapter would see a merge, so none in ``related`` means there was none.
    is_merge_known: bool = False
    #: API 2.1: how many people get a public reply of the staff. ``None``: the adapter cannot tell.
    reply_recipients: int | None = Field(default=None, ge=0)
    #: API 1.5: the adapter could not read the whole ticket from the helpdesk, for example because
    #: the helpdesk cut a long message or the ticket has more messages than the adapter reads. Also
    #: set in ``untrimmed``. The core then lets a person decide.
    is_source_incomplete: bool = False
    #: API 2.3: what is missing, in one or two short sentences for the engineer. The adapter's own
    #: fixed words: never text of the ticket or its customer. ``None``: only the mark is known.
    unread_note: str | None = Field(default=None, max_length=300)
    #: The bundle before ``trim_bundle`` cut it (``None``: nothing was cut). Only for deterministic
    #: rules in this process, so that a long text cannot hide a stop topic (issue #58). It is in no
    #: dump and no ``repr``; a model or a tool result never gets it.
    untrimmed: CanonicalTicketBundle | None = Field(default=None, exclude=True, repr=False)

    def customer_fields(self) -> list[tuple[str, str]]:
        """Label and value of the filled fields of the customer."""
        given = [
            (label, self.custom_fields.get(n)) for n, label in self.customer_field_labels.items()
        ]
        return [(label, value) for label, value in given if value and value.strip()]


class CanonicalAuditEvent(Canonical):
    event_id: str
    ticket_id: str
    event_type: Literal[
        "status_change", "assignment_change", "group_transfer", "priority_change", "other"
    ]
    field: str
    old_value: str | None = None
    new_value: str | None = None
    actor_ref: str | None = None
    occurred_at: AwareDatetime
    is_agent_action: bool = False
    correlation_id: str | None = None


class CanonicalKnowledgeItem(Canonical):
    id: str
    source_type: Literal["article", "template", "approved_solution"]
    title: str
    body: str
    visibility: Literal["public", "internal"]
    acl_scope: str | None = None
    status: Literal["active", "deprecated", "draft"]
    effective_from: date | None = None
    effective_to: date | None = None
    product_version: str | None = None
    language: str
    knowledge_category_ref: str | None = None
    approved_by: str | None = None
    source_updated_at: AwareDatetime


class CanonicalTemplate(Canonical):
    template_id: str
    title: str
    body: str
    group_ref: str | None = None
    enabled: bool = True
    language: str | None = None


class DirectoryItem(Canonical):
    ref: str
    name: str
    parent_ref: str | None = None


class CanonicalDirectory(Canonical):
    groups: list[DirectoryItem] = Field(default_factory=list)
    teams: list[DirectoryItem] = Field(default_factory=list)  # API 1.2
    categories: list[DirectoryItem] = Field(default_factory=list)
    statuses: list[DirectoryItem] = Field(default_factory=list)
    priorities: list[DirectoryItem] = Field(default_factory=list)
    slas: list[DirectoryItem] = Field(default_factory=list)
    staff_access: dict[str, list[str]] = Field(default_factory=dict)


class CanonicalCustomerContext(Canonical):
    contact_ref: str
    organization_ref: str | None = None
    is_vip: bool = False
    open_sales_refs: list[str] = Field(default_factory=list)
    renewal_risk: Literal["none", "low", "medium", "high"] | None = None
    facts: dict[str, str] = Field(default_factory=dict)

    @field_validator("facts")
    @classmethod
    def _current_fact_names(cls, facts: dict[str, str]) -> dict[str, str]:
        for old, new in RENAMED_FACTS:
            if old in facts:
                raise ValueError(f"the fact {old} is called {new} since adapter API 2.0")
        return facts


class NoteRef(Canonical):
    note_id: str
    ticket_id: str
    correlation_id: str
    created_at: AwareDatetime


class WriteResult(Canonical):
    ok: bool
    note_id: str | None = None
    ticket_id: str
    correlation_id: str
    already_existed: bool = False
    new_version: str | None = None
    dry_run: bool = False
    #: API 1.2: the stored text differs from the given one, for example replaced
    #: characters. Differences in white space alone do not count.
    text_changed: bool = False


class MetadataPatch(Canonical):
    status_ref: str | None = None
    priority_ref: str | None = None
    group_ref: str | None = None
    assigned_staff_ref: str | None = None
    assigned_team_ref: str | None = None  # API 1.2
    tags: list[str] | None = None
