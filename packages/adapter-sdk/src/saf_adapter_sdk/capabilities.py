"""What an adapter can do. The core switches behaviour only on these flags."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from .characters import CharacterRanges, checked_ranges
from .models import refuse_old_names

#: The fields of a ``MetadataPatch``.
MetadataField = Literal[
    "status_ref",
    "priority_ref",
    "group_ref",
    "assigned_staff_ref",
    "assigned_team_ref",
    "tags",
]


#: Every connector states them, but no program reads them: they have no effect. They go with the
#: next major version of the interface (3.0), because removing them breaks connectors.
UNUSED_CAPABILITIES = frozenset(
    {
        "supports_webhooks",
        "supports_incremental_cursor",
        "supports_structured_timeline",
        "supports_knowledge_write",
        "supports_correlation_anchor",
    }
)


class RateLimitProfile(BaseModel):
    """Client-side rate limit the adapter honours."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    requests_per_window: int = Field(gt=0)
    window_sec: int = Field(gt=0)
    max_concurrent_requests: int = Field(gt=0)
    daily_quota: int | None = Field(default=None, gt=0)


class AdapterCapabilities(BaseModel):
    """Capability flags; read once at start-up. Those in ``UNUSED_CAPABILITIES`` have no effect."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def _current_names(cls, data: object) -> object:
        return refuse_old_names(data, cls.model_fields)

    supports_webhooks: Literal["none", "create_only", "full"]
    supports_incremental_cursor: bool
    supports_internal_notes: bool
    supports_structured_timeline: bool
    supports_customer_context: bool
    supports_knowledge_write: bool
    supports_correlation_anchor: bool
    supports_optimistic_concurrency: bool
    supports_hard_abort_timeout: bool
    reconcile_window_sec: int = Field(gt=0)
    bot_actor_ref: str | None
    rate_limit_profile: RateLimitProfile
    #: API 1.1: the adapter implements ``CustomerReplyAdapter`` (docs/adr/ADR-013).
    supports_customer_replies: bool = False
    #: API 1.2: the fields ``MetadataChangeAdapter`` can change now. Empty: none can be changed.
    metadata_apply_fields: frozenset[MetadataField] = frozenset()
    #: API 1.2: characters the helpdesk cannot keep (code points, both ends included). A draft
    #: should avoid them: a note gets a replacement, a customer reply is refused.
    unstorable_characters: Annotated[CharacterRanges, AfterValidator(checked_ranges)] = ()
    #: API 1.2: the adapter implements ``TicketFinder``.
    supports_ticket_finder: bool = False
    #: API 1.3: the adapter implements ``TicketSearch``.
    supports_ticket_search: bool = False
    #: What ``updated_at`` means in the search, its order and its filters. ``last_contact``: the
    #: newest message of the customer or reply to the customer, or the creation. An opened ticket
    #: can then show a later time than the list. ``any_change``: the same time as the opened ticket.
    ticket_list_updated: Literal["any_change", "last_contact"] = "any_change"
    #: API 2.4: the version of the program inside the helpdesk that the connector talks to, if there
    #: is one. It is recorded with each answer; nothing depends on it.
    helpdesk_plugin_version: str | None = None
    #: API 2.5: ``settings_hash`` of the settings that decide which data the tools see, for example
    #: the form fields. Never of a key, an address or a time. ``None``: the connector does not tell.
    settings_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
