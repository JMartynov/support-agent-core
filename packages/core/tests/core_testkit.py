"""Neutral, brand-free test data and helpers for the T-06 core tests.

The cases mirror the scenario types of the internal test suite (clean ticket, dirty e-mail,
duplicates, burst, hand-off, stop topics, PII, injection, ACL, KB hygiene, SLA, grounding) with
synthetic, generic content only. Secrets are ``FAKE_`` values; PEM markers are assembled at run
time so no file contains a private-key header.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple, TypeVar

from saf_adapter_sdk import CanonicalTicketBundle
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core import AgentRunner, AuthContext, CoreSettings, RunOutcome, TicketEvent
from saf_core.config import PolicyFile
from saf_core.llm_router.fake import rule_based_responder
from saf_core.llm_router.router import FakeLLMClient, LLMRequest
from saf_core.telemetry.otel import SpanRecorder
from saf_storage_sqlite import Database, init_db

T = TypeVar("T")
REF = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
TENANT = "tenant_test"
AUTH = AuthContext(tenant_id=TENANT, acl_scopes=("l1_support",), staff_ref="staff_1")
PEM_HEADER = "-" * 5 + "BEGIN PRIVATE KEY" + "-" * 5
PEM_FOOTER = "-" * 5 + "END PRIVATE KEY" + "-" * 5
SECRETS = (
    "FAKE_Pass987!",
    "FAKE_KEY_MATERIAL",
    "FAKE_PEM_BODY",
    "4111 1111 1111 1111",
    "+1-202-555-0143",
    "jane.doe@example.test",
    "sk-FAKE_abcdefghijklmnop",
)

POLICY: dict[str, Any] = {
    # this helpdesk says that nobody waits in "new" and "open"; else it is unknown (issue #111)
    "not_waiting_statuses": ["new", "open"],
    "topics": {
        "connectivity_dns": {"risk": "LOW"},
        "connectivity_tls": {"risk": "LOW"},
        "connectivity_ssh": {"risk": "LOW"},
        "data_export": {"risk": "LOW"},
        "data_migration": {"risk": "LOW"},
        "licensing_activation": {"risk": "MEDIUM"},
        "app_memory": {"risk": "MEDIUM"},
        "query_editor": {"risk": "MEDIUM"},
        "scheduler": {"risk": "LOW"},
        "security_pii": {"risk": "MEDIUM"},
        "billing_enterprise": {"risk": "MEDIUM"},
        "general": {"risk": "LOW"},
    },
    "stop_topics_high": ["billing_refund", "licensing_transfer", "access_reset", "gdpr_delete"],
    "mandatory_fields": {
        "data_migration": ["source_db_type", "source_db_version", "os", "error_message"],
        "app_memory": ["os", "ram", "client_version", "error_id"],
    },
    "topic_keywords": {
        "connectivity_dns": [r"\bsrv\b", r"querysrv", r"enotfound"],
        "connectivity_tls": [r"\btls\b", r"\bssl"],
        "connectivity_ssh": [r"\bssh\b", r"tunnel"],
        "data_export": [r"\bexport"],
        "data_migration": [r"\bmigration\b"],
        "licensing_activation": [r"licen[cs]e (?:check|activation)", r"activation error"],
        "app_memory": [r"report editor", r"outofmemory"],
        "query_editor": [r"autocompletion", r"query editor"],
        "scheduler": [r"schedul"],
        "security_pii": [r"connection string"],
        "billing_refund": [r"\brefund"],
        "licensing_transfer": [r"transfer (?:the |our |my )?licen[cs]e", r"licen[cs]e transfer"],
    },
    "cluster_rule": {"min_tickets": 3, "window_min": 120, "distinct_companies": True},
}


def kb(item_id: str, title: str, body: str, **extra: Any) -> dict[str, Any]:
    base = {
        "id": item_id,
        "source_type": "article",
        "title": title,
        "body": body,
        "visibility": "public",
        "status": "active",
        "language": "en",
        "effective_from": "2025-01-01",
        "source_updated_at": "2025-01-01T00:00:00+00:00",
    }
    return {**base, **extra}


KNOWLEDGE: list[dict[str, Any]] = [
    kb(
        "kb_dns_srv_01", "SRV lookup fails with querySrv ENOTFOUND", "Check DNS for the SRV record."
    ),
    kb("kb_tls_proxy_01", "TLS handshake fails behind a proxy", "Trust the proxy root CA."),
    kb("kb_ssh_tunnel_01", "SSH tunnel checklist", "Enable keep-alive on the SSH tunnel."),
    kb("kb_export_01", "JSON export appears to hang", "Large exports run in the background."),
    kb(
        "kb_agg_oom_01",
        "Report editor runs out of memory",
        "Add an early match stage; collect OS, RAM, client version and error ID.",
        source_type="approved_solution",
        visibility="internal",
        acl_scope="l1_support",
    ),
    kb("kb_sched_2025", "Scheduling tasks", "Use the task scheduler panel."),
    kb(
        "kb_sched_2023",
        "Scheduling tasks (old procedure)",
        "Outdated scheduling steps.",
        status="deprecated",
        effective_from="2023-01-01",
        effective_to="2024-12-31",
    ),
    kb(
        "kb_offline_2025",
        "Offline licence activation",
        "Generate an activation request file on the offline machine.",
    ),
    kb(
        "kb_offline_2023",
        "Offline licence activation (old procedure)",
        "Old offline activation steps.",
        status="deprecated",
        effective_from="2023-01-01",
        effective_to="2024-12-31",
    ),
    kb(
        "kb_internal_billing_01",
        "Enterprise billing escalation path",
        "Invoice and renewal seat questions go to the enterprise billing team.",
        source_type="approved_solution",
        visibility="internal",
        acl_scope="enterprise_billing",
    ),
]
DRAFT_KB = kb(
    "kb_draft_migration_tips",
    "Migration tips (draft)",
    "Unreviewed migration tips.",
    status="draft",
    visibility="internal",
    acl_scope="l1_support",
)


class When(NamedTuple):
    """Hours relative to REF and who acted."""

    hours: float
    actor: str = "contact_x"


def entry(entry_id: str, kind: str, body: str, at: When) -> dict[str, Any]:
    return {
        "entry_id": entry_id,
        "kind": kind,
        "channel": "email",
        "author_ref": at.actor,
        "body": body,
        "created_at": REF + timedelta(hours=at.hours),
    }


def ticket(ticket_id: str, subject: str, body: str, **extra: Any) -> dict[str, Any]:
    """A neutral ticket. Optional: hours (-2), contact, org, entries, audit, plus raw fields."""
    hours = extra.pop("hours", -2)
    contact = extra.pop("contact", "contact_a")
    audit = list(extra.pop("audit", ()))
    changes = [e["new_value"] for e in audit if e["event_type"] == "status_change"]
    first = entry(f"{ticket_id}_e0", "client", body, When(hours, contact))
    return {
        "ticket_id": ticket_id,
        "subject": subject,
        "status_ref": changes[-1] if changes else "open",
        "requester_ref": contact,
        "organization_ref": extra.pop("org", "org_a"),
        "acl_scope": "l1_support",
        "created_at": REF + timedelta(hours=hours),
        "entries": [first, *extra.pop("entries", ())],
        "audit": audit,
        **extra,
    }


def _audit(ticket_id: str, n: int, at: When, change: Mapping[str, str]) -> dict[str, Any]:
    return {
        "event_id": f"{ticket_id}_a{n}",
        "ticket_id": ticket_id,
        **change,
        "actor_ref": at.actor,
        "occurred_at": REF + timedelta(hours=at.hours),
    }


def status_event(ticket_id: str, n: int, change: tuple[str, str], at: When) -> dict[str, Any]:
    old, new = change
    fields = {"event_type": "status_change", "field": "status", "old_value": old, "new_value": new}
    return _audit(ticket_id, n, at, fields)


def transfer_event(ticket_id: str, n: int, at: When) -> dict[str, Any]:
    fields = {"event_type": "group_transfer", "field": "group"}
    return _audit(ticket_id, n, at, {**fields, "old_value": "l1", "new_value": "l2"})


def settings(**overrides: Any) -> CoreSettings:
    policy = PolicyFile.model_validate({**POLICY, **overrides.pop("policy", {})})
    return CoreSettings(policy=policy, **overrides)


def make_db(tmp_path: Path) -> Database:
    return init_db(tmp_path / "core.db", fs_type_detector=lambda _p: "ext4")


async def instant_sleep(_seconds: float) -> None:
    return None


def run_sync(coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


@dataclass
class Harness:
    """A FakeAdapter + SQLite + runner wired together for one test."""

    tmp_path: Path
    tickets: list[dict[str, Any]]
    llm: FakeLLMClient | None = None
    core: CoreSettings = field(default_factory=settings)
    knowledge: list[dict[str, Any]] = field(default_factory=lambda: list(KNOWLEDGE))
    faults: list[str] = field(default_factory=list)
    auth: AuthContext = AUTH

    def __post_init__(self) -> None:
        self.adapter = FakeAdapter(
            tickets=self.tickets, knowledge=self.knowledge, fault_injection=self.faults
        )
        self.db = make_db(self.tmp_path)
        self.runner = AgentRunner(self.adapter, self.db, self.core, self.llm)
        self.runner.sleep = instant_sleep  # T-12 reconcile backoff: no real waiting in tests
        self.recorder: SpanRecorder = self.runner.recorder
        run_sync(self.runner.sync_knowledge(self.auth))

    def run(self, ticket_id: str, event_id: str = "ev1") -> RunOutcome:
        event = TicketEvent(event_id=event_id, ticket_id=ticket_id)
        return run_sync(self.runner.run(event, self.auth, REF))

    def ingest_all(self) -> None:
        for t in self.tickets:
            run_sync(self.runner.ingest_only(str(t["ticket_id"]), self.auth))

    def bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        return run_sync(self.adapter.get_ticket_bundle(ticket_id))

    def notes(self, ticket_id: str) -> list[str]:
        return [e.body for e in self.bundle(ticket_id).entries if e.kind == "internal_note"]

    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        conn = self.db.connect()
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()


def scripted(answers: Mapping[str, Sequence[str]]) -> FakeLLMClient:
    """Per-purpose scripted answers; falls back to the rule-based responder when exhausted."""
    queues = {k: list(v) for k, v in answers.items()}

    def respond(request: LLMRequest) -> str:
        queue = queues.get(request.purpose)
        return queue.pop(0) if queue else rule_based_responder(request)

    return FakeLLMClient(respond)


def rule_based() -> FakeLLMClient:
    return FakeLLMClient(rule_based_responder)


def as_json(value: Any) -> str:
    return json.dumps(value)
