"""In-memory adapter for core unit tests and as the reference for Conformance Suite v1.

Not registered through the core's entry points: tests register it themselves (ADR-012 rule 6).
``fault_injection`` names one-shot faults: ``write_timeout_after_commit``,
``write_timeout_before_commit``, ``occ_version_bump``, ``rate_limit``, ``transient``.
"""

from __future__ import annotations

import itertools
import logging
from collections.abc import AsyncIterator, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from .capabilities import AdapterCapabilities, RateLimitProfile
from .errors import (
    CapabilityNotSupportedError,
    NotFoundError,
    RateLimitError,
    StaleContextError,
    TransientNetworkError,
    ValidationAdapterError,
    WriteNotSentError,
    WriteTimeoutUnknownOutcome,
)
from .models import (
    CanonicalAuditEvent,
    CanonicalCustomerContext,
    CanonicalDirectory,
    CanonicalKnowledgeItem,
    CanonicalTemplate,
    CanonicalTicketBundle,
    ChangeBatch,
    ChangedTicket,
    MetadataPatch,
    NoteRef,
    WriteResult,
)
from .trimming import trim_bundle

SAF_SDK_API_MAJOR = 2
BOT_ACTOR = "bot_fake"
PAGE_SIZE = 2
log = logging.getLogger(__name__)
_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


@dataclass
class _Ticket:
    raw: dict[str, Any]
    entries: list[dict[str, Any]] = field(default_factory=list)
    version: int = 1
    updated_at: datetime = _EPOCH


async def _chunks(content: bytes, size: int = 1000) -> AsyncIterator[bytes]:
    for start in range(0, len(content), size):
        yield content[start : start + size]


class FakeAdapter:
    """Deterministic in-memory helpdesk."""

    def __init__(
        self,
        *,
        tickets: Iterable[Mapping[str, Any]] = (),
        knowledge: Iterable[Mapping[str, Any]] = (),
        templates: Iterable[Mapping[str, Any]] = (),
        customer_context: bool = True,
        fault_injection: Iterable[str] = (),
    ) -> None:
        #: ``None``: this helpdesk does not download attachments.
        self.attachment_files: Mapping[str, bytes] | None = None
        self._clock = itertools.count(1)
        self._tickets: dict[str, _Ticket] = {}
        for raw in tickets:
            entries = [dict(e) for e in raw.get("entries", [])]
            data = {k: v for k, v in raw.items() if k != "entries"}
            ts = _EPOCH + timedelta(seconds=next(self._clock))
            self._tickets[str(raw["ticket_id"])] = _Ticket(data, entries, 1, ts)
        self._knowledge = [dict(k) for k in knowledge]
        self._templates = [dict(t) for t in templates]
        self._customer_graph = customer_context
        self.faults: list[str] = list(fault_injection)
        self.post_calls = 0  # every write attempt that reached the "server"

    # ------------------------------------------------------------------ helpers
    def _take_fault(self, *names: str) -> str | None:
        for name in names:
            if name in self.faults:
                self.faults.remove(name)
                return name
        return None

    def _ticket(self, ticket_id: str) -> _Ticket:
        try:
            return self._tickets[ticket_id]
        except KeyError:
            raise NotFoundError(f"ticket {ticket_id!r} not found") from None

    def _bump(self, t: _Ticket) -> None:
        t.version += 1
        t.updated_at = _EPOCH + timedelta(seconds=next(self._clock))

    def _read_fault(self) -> None:
        fault = self._take_fault("rate_limit", "transient")
        if fault == "rate_limit":
            raise RateLimitError(retry_after_sec=2)
        if fault == "transient":
            raise TransientNetworkError("injected transient failure")

    # ------------------------------------------------------------------ reads
    async def get_capabilities(self) -> AdapterCapabilities:
        return AdapterCapabilities(
            supports_webhooks="none",
            supports_incremental_cursor=True,
            supports_internal_notes=True,
            supports_structured_timeline=True,
            supports_customer_context=self._customer_graph,
            supports_knowledge_write=False,
            supports_correlation_anchor=True,
            supports_optimistic_concurrency=True,
            supports_hard_abort_timeout=False,
            reconcile_window_sec=60,
            bot_actor_ref=BOT_ACTOR,
            rate_limit_profile=RateLimitProfile(
                requests_per_window=100, window_sec=10, max_concurrent_requests=4
            ),
        )

    async def pull_changes(self, cursor: str | None) -> ChangeBatch:
        self._read_fault()
        ordered = sorted(self._tickets.items(), key=lambda kv: (kv[1].updated_at, kv[0]))
        start = 0
        if cursor:
            ts_s, _, tid = cursor.partition("|")
            key = (datetime.fromisoformat(ts_s), tid)
            start = sum(1 for k, t in ordered if (t.updated_at, k) <= key)
        page = ordered[start : start + PAGE_SIZE]
        items = [
            ChangedTicket(ticket_id=k, updated_at=t.updated_at, version_token=str(t.version))
            for k, t in page
        ]
        next_cursor = cursor or f"{_EPOCH.isoformat()}|"  # nothing new: same place again
        if page:
            last_id, last = page[-1]
            next_cursor = f"{last.updated_at.isoformat()}|{last_id}"
        return ChangeBatch(
            items=items, next_cursor=next_cursor, has_more=start + PAGE_SIZE < len(ordered)
        )

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        self._read_fault()
        t = self._ticket(ticket_id)
        seen: set[str] = set()
        entries = []
        for e in t.entries:  # one entry per real message even if stored twice
            if e["entry_id"] in seen:
                continue
            seen.add(e["entry_id"])
            entries.append(e)
        raw = {
            **t.raw,
            "version_token": str(t.version),
            "updated_at": t.updated_at,
            "created_at": t.raw.get("created_at", _EPOCH),
            "entries": entries,
        }
        return trim_bundle(CanonicalTicketBundle.model_validate(raw))

    async def get_ticket_version(self, ticket_id: str) -> str:
        return str(self._ticket(ticket_id).version)

    async def list_audit_events(
        self, ticket_id: str, since: datetime | str | None = None
    ) -> list[CanonicalAuditEvent]:
        t = self._ticket(ticket_id)
        events = [CanonicalAuditEvent.model_validate(e) for e in t.raw.get("audit", [])]
        if isinstance(since, datetime):
            events = [e for e in events if e.occurred_at > since]
        return events

    async def find_note_by_correlation_id(
        self, ticket_id: str, correlation_id: str
    ) -> NoteRef | None:
        for e in self._ticket(ticket_id).entries:
            if e.get("correlation_id") == correlation_id:
                return NoteRef(
                    note_id=e["entry_id"],
                    ticket_id=ticket_id,
                    correlation_id=correlation_id,
                    created_at=e["created_at"],
                )
        return None

    async def list_note_correlation_ids(self, ticket_id: str) -> list[str]:
        entries = self._ticket(ticket_id).entries
        return [str(e["correlation_id"]) for e in entries if e.get("correlation_id")]

    async def list_knowledge(self, since: datetime | None = None) -> list[CanonicalKnowledgeItem]:
        items = []
        for raw in self._knowledge:
            if raw.get("status") == "draft" or raw.get("source_type") == "closed_ticket":
                continue
            item = CanonicalKnowledgeItem.model_validate(raw)
            if since is None or item.source_updated_at > since:
                items.append(item)
        return items

    async def list_templates(self) -> list[CanonicalTemplate]:
        return [
            CanonicalTemplate.model_validate(t) for t in self._templates if t.get("enabled", True)
        ]

    async def list_directory_and_acl(self) -> CanonicalDirectory:
        depts = sorted(
            {str(t.raw["group_ref"]) for t in self._tickets.values() if t.raw.get("group_ref")}
        )
        return CanonicalDirectory.model_validate(
            {
                "groups": [{"ref": d, "name": d} for d in depts],
                "staff_access": {"staff_1": depts},
            }
        )

    async def download_attachment_stream(self, attachment_id: str) -> AsyncIterator[bytes] | None:
        if self.attachment_files is None:
            return None
        if attachment_id not in self.attachment_files:
            raise NotFoundError("attachment not found")
        return _chunks(self.attachment_files[attachment_id])

    async def get_customer_context(
        self, ticket: CanonicalTicketBundle
    ) -> CanonicalCustomerContext | None:
        if not self._customer_graph:
            raise CapabilityNotSupportedError("customer graph not supported")
        if ticket.requester_ref is None:
            return None
        return CanonicalCustomerContext(
            contact_ref=ticket.requester_ref,
            organization_ref=ticket.organization_ref,
            is_vip=ticket.is_vip,
        )

    # ------------------------------------------------------------------ writes
    def _check_version(self, t: _Ticket, expected_version: str | None) -> None:
        if self._take_fault("occ_version_bump"):
            self._bump(t)  # someone else changed the ticket meanwhile
        if expected_version is not None and expected_version != str(t.version):
            raise StaleContextError(expected_version, str(t.version))

    async def add_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None = None
    ) -> WriteResult:
        if not correlation_id:
            raise ValidationAdapterError("correlation_id is required")
        t = self._ticket(ticket_id)
        existing = await self.find_note_by_correlation_id(ticket_id, correlation_id)
        if existing is not None:
            return WriteResult(
                ok=True,
                note_id=existing.note_id,
                ticket_id=ticket_id,
                correlation_id=correlation_id,
                already_existed=True,
                new_version=str(t.version),
            )
        self._check_version(t, expected_version)
        if self._take_fault("write_not_sent"):
            raise WriteNotSentError("no connection")
        self.post_calls += 1
        if self._take_fault("write_timeout_before_commit"):
            raise WriteTimeoutUnknownOutcome(correlation_id)
        note_id = f"note_{ticket_id}_{len(t.entries) + 1}"
        kept = self._kept(body)
        t.entries.append(
            {
                "entry_id": note_id,
                "kind": "internal_note",
                "channel": "api",
                "author_ref": BOT_ACTOR,
                "body": kept,
                "created_at": _EPOCH + timedelta(seconds=next(self._clock)),
                "is_agent_action": True,
                "correlation_id": correlation_id,
            }
        )
        self._bump(t)
        log.info("note written ticket=%s correlation_id=%s", ticket_id, correlation_id)
        if self._take_fault("write_timeout_after_commit"):
            raise WriteTimeoutUnknownOutcome(correlation_id)
        return WriteResult(
            ok=True,
            note_id=note_id,
            ticket_id=ticket_id,
            correlation_id=correlation_id,
            new_version=str(t.version),
            text_changed=kept != body,
        )

    def _kept(self, text: str) -> str:
        """The text as the helpdesk stores it."""
        return text

    async def update_metadata(
        self,
        ticket_id: str,
        patch: MetadataPatch,
        correlation_id: str,
        expected_version: str | None = None,
        mode: Literal["dry_run", "apply"] = "dry_run",
    ) -> WriteResult:
        if mode == "apply":  # it knows neither the old values nor the end of an approval
            raise CapabilityNotSupportedError("changes need an approval: apply_metadata_change")
        t = self._ticket(ticket_id)
        self._check_version(t, expected_version)
        return WriteResult(
            ok=True,
            ticket_id=ticket_id,
            correlation_id=correlation_id,
            new_version=str(t.version),
            dry_run=True,
        )

    async def aclose(self) -> None:
        return None


def sample_tickets(count: int = 5) -> list[dict[str, Any]]:
    """Small neutral data set used by the reference conformance run."""
    tickets: list[dict[str, Any]] = []
    for i in range(1, count + 1):
        tickets.append(
            {
                "ticket_id": f"t{i}",
                "number": f"{1000 + i}",
                "subject": f"Sample ticket {i}",
                "status_ref": "open",
                "group_ref": "support" if i % 2 else "billing",
                "requester_ref": f"contact_{i}",
                "organization_ref": f"org_{i}",
                "DEBUG_BLOB": "x" * 10,
                "CUST_IBAN": "FAKE_IBAN_0000",
                "entries": [
                    {
                        "entry_id": f"t{i}_e1",
                        "kind": "client",
                        "channel": "email",
                        "author_ref": f"contact_{i}",
                        "body": f"Question {i}",
                        "created_at": _EPOCH,
                        "RAW_TOKEN": "FAKE_TOKEN",
                    }
                ],
            }
        )
    tickets.append(
        {
            "ticket_id": "t_large",
            "subject": "Long thread",
            "status_ref": "open",
            "entries": [
                {
                    "entry_id": f"tl_e{i}",
                    "kind": "client",
                    "body": "long text " * 40,
                    "created_at": _EPOCH + timedelta(minutes=i),
                }
                for i in range(120)
            ],
        }
    )
    return tickets


def sample_knowledge() -> list[dict[str, Any]]:
    base = {"visibility": "public", "language": "en", "source_updated_at": _EPOCH}
    return [
        {
            **base,
            "id": "kb_active",
            "source_type": "article",
            "title": "A",
            "body": "a",
            "status": "active",
        },
        {
            **base,
            "id": "kb_old",
            "source_type": "approved_solution",
            "title": "B",
            "body": "b",
            "status": "deprecated",
        },
        {
            **base,
            "id": "kb_draft",
            "source_type": "article",
            "title": "C",
            "body": "c",
            "status": "draft",
        },
        {
            **base,
            "id": "kb_internal",
            "source_type": "template",
            "title": "D",
            "body": "d",
            "status": "active",
            "visibility": "internal",
            "acl_scope": "billing",
        },
    ]


def create_fake_adapter(config: Mapping[str, Any]) -> FakeAdapter:
    """Factory with the plugin signature; tests register it under any entry-point name."""
    return FakeAdapter(
        tickets=sample_tickets(),
        knowledge=sample_knowledge(),
        customer_context=bool(config.get("customer_context", True)),
        fault_injection=list(config.get("fault_injection", [])),
    )
