"""``FakeAdapter`` with the optional customer-reply port, for tests.

Extra one-shot faults: ``reply_timeout_after_commit``, ``reply_timeout_before_commit``,
``reply_silent_success`` (acknowledged, not stored), ``reply_crossed`` (the customer writes while
the POST is on its way), ``reply_text_changed``, ``reply_version_race`` (another change between
the caller's check and the adapter's own), ``reply_rate_limit``, ``reply_delivery_failed``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from .capabilities import AdapterCapabilities
from .errors import (
    RateLimitError,
    SilentWriteFailureError,
    StaleContextError,
    WriteNotSentError,
    WriteTimeoutUnknownOutcome,
)
from .fake_adapter import _EPOCH, FakeAdapter, _Ticket, sample_knowledge, sample_tickets
from .metadata_changes import StillAllowed
from .models import CanonicalTimelineEntry
from .replies import (
    IN_PROCESS,
    ConnectionFacts,
    ReplyContext,
    ReplyDisplay,
    ReplyLookup,
    ReplyNotPossibleError,
    ReplyRef,
    ReplyRequest,
    reply_match_hash,
)

SENDER = "agent_sender"


class FakeReplyAdapter(FakeAdapter):
    """Every ticket with a requester has the thread ``thread_<ticket_id>``."""

    def __init__(
        self, *, test_recipients: Iterable[str] = (), test_system: bool = True, **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.test_recipients = set(test_recipients)
        self.test_system = test_system
        self.connection: ConnectionFacts | None = (
            ConnectionFacts(emulator=True, address=IN_PROCESS) if test_system else None
        )
        self.now: Callable[[], datetime] = lambda: datetime.now(UTC)
        self.reply_posts = 0  # every reply that reached the "server"

    def sending_key_variables(self) -> tuple[str, ...]:
        return ("SAF_FAKE_SENDING_KEY",)

    async def get_capabilities(self) -> AdapterCapabilities:
        caps = await super().get_capabilities()
        return caps.model_copy(update={"supports_customer_replies": True})

    def add_customer_message(self, ticket_id: str, body: str) -> str:
        """The customer (or, in a test, anyone else) writes on the thread."""
        return self._append(self._ticket(ticket_id), "client", body)

    def replies(self, ticket_id: str) -> list[str]:
        return [str(e["body"]) for e in self._sent(ticket_id)]

    def _append(self, t: _Ticket, kind: str, body: str, **extra: Any) -> str:
        entry_id = f"msg_{t.raw['ticket_id']}_{len(t.entries) + 1}"
        created = _EPOCH + timedelta(seconds=next(self._clock))
        entry = {"entry_id": entry_id, "kind": kind, "channel": "chat", "body": body}
        entry["message_ref"] = entry_id
        t.entries.append({**entry, "created_at": created, **extra})
        self._bump(t)
        return entry_id

    def _sent(self, ticket_id: str) -> list[dict[str, Any]]:
        return [e for e in self._ticket(ticket_id).entries if e.get("author_ref") == SENDER]

    async def get_reply_context(
        self, ticket_id: str, own_notes: Collection[str] = ()
    ) -> ReplyContext:
        self._read_fault()
        t = self._ticket(ticket_id)
        recipient = t.raw.get("requester_ref")
        messages = [e for e in t.entries if e["kind"] in ("client", "staff")]
        if not recipient or not messages:
            raise ReplyNotPossibleError("no_thread")
        return ReplyContext(
            ticket_id=ticket_id,
            thread_ref=f"thread_{ticket_id}",
            channel="chat",
            recipient_ref=str(recipient),
            version_token=str(t.version),
            context_token=_context_token(t, own_notes),
            after_message_ref=str(messages[-1]["entry_id"]),
            is_test_target=self.test_system and recipient in self.test_recipients,
            test_target_basis="test_system:fake" if self.test_system else None,
            connection=self.connection,
            requester_ref=str(recipient),
            display=ReplyDisplay(
                recipient=f"{recipient}@example.test", sender=SENDER, system="fake helpdesk"
            ),
            acl_scope=t.raw.get("acl_scope"),
            is_legal_or_billing_hold=bool(t.raw.get("is_legal_or_billing_hold")),
            subject=str(t.raw.get("subject", "")),
            number=t.raw.get("number"),
            entries=[CanonicalTimelineEntry.model_validate(e) for e in t.entries],
            customer_fields=[
                (label, t.raw["custom_fields"][name])
                for name, label in t.raw.get("customer_field_labels", {}).items()
            ],
        )

    async def find_customer_reply(self, lookup: ReplyLookup) -> ReplyRef | None:
        self._read_fault()
        ids = [e["entry_id"] for e in self._ticket(lookup.ticket_id).entries]
        start = ids.index(lookup.after_message_ref) + 1 if lookup.after_message_ref in ids else None
        if start is None:
            return None
        later = self._ticket(lookup.ticket_id).entries[start:]
        for index, entry in enumerate(later):
            ours = entry.get("author_ref") == SENDER
            if ours and reply_match_hash(str(entry["body"])) == lookup.match_hash:
                crossed = any(e["kind"] == "client" for e in later[:index])
                return _ref(entry, lookup.thread_ref).model_copy(update={"crossed": crossed})
        return None

    async def send_customer_reply(
        self, request: ReplyRequest, still_allowed: StillAllowed | None = None
    ) -> ReplyRef:
        existing = await self.find_customer_reply(request.lookup())
        if existing is not None:
            return existing.model_copy(update={"already_existed": True})
        if self._take_fault("reply_version_race"):
            self.add_customer_message(request.ticket_id, "one more thing")
        _compare(request, await self.get_reply_context(request.ticket_id, request.own_notes))
        if self._take_fault("reply_rate_limit"):
            raise RateLimitError(retry_after_sec=2)
        if self.now() >= request.not_after:
            raise ReplyNotPossibleError("approval_expired")
        if still_allowed is not None:
            still_allowed()
        return self._store_reply(request)

    def _store_reply(self, request: ReplyRequest) -> ReplyRef:
        """The single POST with its injected outcomes."""
        if self._take_fault("write_not_sent"):
            raise WriteNotSentError("no connection")
        self.reply_posts += 1
        if self._take_fault("reply_timeout_before_commit"):
            raise WriteTimeoutUnknownOutcome(request.correlation_id)
        if self._take_fault("reply_silent_success"):
            raise SilentWriteFailureError("reply acknowledged but not readable")
        delivery = "failed" if self._take_fault("reply_delivery_failed") else "sent"
        ticket = self._ticket(request.ticket_id)
        crossed = self._take_fault("reply_crossed")
        if crossed:
            self._append(ticket, "client", "I just found something else.")
        changed = self._take_fault("reply_text_changed")
        stored = f"{request.text} (sent by the helpdesk)" if changed else request.text
        ours = {"author_ref": SENDER, "is_agent_action": True, "delivery": delivery}
        self._append(ticket, "staff", stored, **ours)
        if self._take_fault("reply_timeout_after_commit"):
            raise WriteTimeoutUnknownOutcome(request.correlation_id)
        flags = {"crossed": crossed, "text_changed": changed}
        return _ref(ticket.entries[-1], request.thread_ref).model_copy(update=flags)


def _compare(request: ReplyRequest, now: ReplyContext) -> None:
    """The adapter's own check, right before the POST."""
    expected = (request.expected_version, request.expected_context)
    actual = (now.version_token, now.context_token)
    if actual != expected:
        raise StaleContextError(request.expected_version, now.version_token)
    if (now.thread_ref, now.recipient_ref) != (request.thread_ref, request.recipient_ref):
        raise ReplyNotPossibleError("recipient_changed")
    if request.test_only and not now.is_test_target:
        raise ReplyNotPossibleError("not_a_test_target")


def _context_token(t: _Ticket, own_notes: Collection[str]) -> str:
    notes = [e for e in t.entries if e["kind"] == "internal_note"]
    own = [e for e in notes if e["entry_id"] in own_notes]
    entries = [[e["entry_id"], e["kind"], e["body"]] for e in t.entries if e not in own]
    fields = {k: v for k, v in t.raw.items() if k != "audit"}
    state = json.dumps([fields, entries], sort_keys=True, default=str)
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def _ref(entry: Mapping[str, Any], thread_ref: str) -> ReplyRef:
    return ReplyRef(
        message_ref=str(entry["entry_id"]),
        thread_ref=thread_ref,
        created_at=entry["created_at"],
        delivery=entry.get("delivery", "sent"),
    )


def create_fake_reply_adapter(config: Mapping[str, Any]) -> FakeReplyAdapter:
    """Factory with the plugin signature; tests register it under any entry-point name."""
    return FakeReplyAdapter(
        tickets=sample_tickets(),
        knowledge=sample_knowledge(),
        fault_injection=list(config.get("fault_injection", [])),
        test_recipients=list(config.get("test_recipients", [])),
        test_system=bool(config.get("test_system", True)),
    )
