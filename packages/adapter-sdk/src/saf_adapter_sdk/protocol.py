"""The adapter ports and the simulation backend port (ADR-012).

V1 has no destructive methods: no ``delete_*``, no ``update_permissions``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import Field

from .capabilities import AdapterCapabilities
from .models import Canonical as _Canonical
from .models import (
    CanonicalAuditEvent,
    CanonicalCustomerContext,
    CanonicalDirectory,
    CanonicalKnowledgeItem,
    CanonicalTemplate,
    CanonicalTicketBundle,
    ChangeBatch,
    MetadataPatch,
    NoteRef,
    WriteResult,
)

#: Every method of the protocol, in documentation order (CONF-03 checks them).
PROTOCOL_METHODS: tuple[str, ...] = (
    "get_capabilities",
    "pull_changes",
    "get_ticket_bundle",
    "get_ticket_version",
    "list_audit_events",
    "find_note_by_correlation_id",
    "list_knowledge",
    "list_templates",
    "list_directory_and_acl",
    "download_attachment_stream",
    "get_customer_context",
    "add_internal_note",
    "update_metadata",
    "aclose",
)


@runtime_checkable
class TicketSystemAdapter(Protocol):
    """The only contract between the core and a helpdesk."""

    async def get_capabilities(self) -> AdapterCapabilities: ...

    async def pull_changes(self, cursor: str | None) -> ChangeBatch: ...

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle: ...

    async def get_ticket_version(self, ticket_id: str) -> str: ...

    async def list_audit_events(
        self, ticket_id: str, since: datetime | str | None = None
    ) -> list[CanonicalAuditEvent]: ...

    async def find_note_by_correlation_id(
        self, ticket_id: str, correlation_id: str
    ) -> NoteRef | None: ...

    async def list_knowledge(
        self, since: datetime | None = None
    ) -> list[CanonicalKnowledgeItem]: ...

    async def list_templates(self) -> list[CanonicalTemplate]: ...

    async def list_directory_and_acl(self) -> CanonicalDirectory: ...

    async def download_attachment_stream(
        self, attachment_id: str
    ) -> AsyncIterator[bytes] | None: ...

    async def get_customer_context(
        self, ticket: CanonicalTicketBundle
    ) -> CanonicalCustomerContext | None: ...

    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> WriteResult: ...

    async def update_metadata(
        self,
        ticket_id: str,
        patch: MetadataPatch,
        correlation_id: str,
        expected_version: str | None = None,
        mode: Literal["dry_run", "apply"] = "dry_run",
    ) -> WriteResult:
        """Changes nothing. ``apply`` is deprecated and refused with
        ``CapabilityNotSupportedError`` (CONF-29); it goes with version 3.0."""
        ...

    async def aclose(self) -> None: ...


# ------------------------------------------------------------------- simulation backend (ADR-012)


class RunManifest(_Canonical):
    """Every object a seed run created, in creation order (cleanup uses only this)."""

    run_id: str
    backend: str
    created: list[dict[str, str]] = Field(default_factory=list)


@runtime_checkable
class NoteMarkerSource(Protocol):
    """Optional for an adapter: the markers of a ticket's notes."""

    async def list_note_correlation_ids(self, ticket_id: str) -> list[str]:
        """The ``correlation_id`` of every note on the ticket that has one, not only of those in
        the size-capped bundle; as complete as ``find_note_by_correlation_id``."""
        ...


@runtime_checkable
class RecalculationSource(Protocol):
    """Optional for an adapter whose helpdesk changes a ticket's version by itself."""

    async def only_recalculated(self, ticket_id: str, since: str, until: str) -> bool:
        """Whether from version ``since`` to ``until`` only the helpdesk itself recalculated
        values. ``False`` whenever a person, a rule or the customer may have changed something."""
        ...


async def is_same_version(adapter: object, ticket_id: str, before: str, now: str) -> bool:
    """Whether nobody changed the ticket between two versions."""
    if before == now:
        return True
    if not isinstance(adapter, RecalculationSource):
        return False
    return await adapter.only_recalculated(ticket_id, before, now)


class VerifyReport(_Canonical):
    run_id: str
    passed: list[str] = Field(default_factory=list)
    failed: dict[str, str] = Field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failed


class CleanupReport(_Canonical):
    run_id: str
    removed: int = 0
    warnings: list[str] = Field(default_factory=list)


@runtime_checkable
class SimBackend(Protocol):
    """Seeds, verifies and cleans a test system for ``ticket-sim``; guards live systems itself."""

    async def seed(self, fixtures: Path, run_id: str) -> RunManifest: ...

    async def verify(
        self, manifest: RunManifest, expectations: Mapping[str, Any]
    ) -> VerifyReport: ...

    async def cleanup(self, manifest: RunManifest) -> CleanupReport: ...

    def adapter(self) -> TicketSystemAdapter: ...
