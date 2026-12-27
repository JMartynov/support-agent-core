"""Optional customer-reply port (H-07, ADR-013). Adapters without it are unaffected.

An adapter that sets ``AdapterCapabilities.supports_customer_replies`` also implements
:class:`CustomerReplyAdapter`. The core sends only a text a person approved; the adapter re-checks
version, conversation and recipient right before its single POST.

Rules for implementations:

- ``get_reply_context`` reads the whole conversation. ``context_token`` changes with every ticket
  field, message or note, except the notes named in ``own_notes`` (ids the core recorded when it
  wrote them; a marker in a note's text proves nothing). It raises ``ReplyNotPossibleError`` when
  there is no single, safe place to send to; it never falls back to a logged record.
- ``send_customer_reply`` looks for the reply first (``already_existed``), then compares version,
  conversation and recipient (``StaleContextError``), reads the newest messages as its very last
  request, then posts once. Afterwards it reports messages that crossed ours. Errors are
  classified by phase as for notes. With ``test_only`` it refuses anything but a test target.
- ``find_customer_reply`` matches by thread, sender, text hash and position after
  ``after_message_ref``; the message itself carries no reference marker.
- Nothing logs the text, an e-mail address or a delivery identifier.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Collection
from typing import Literal, Protocol, runtime_checkable

from pydantic import Field

from .errors import ValidationAdapterError
from .metadata_changes import StillAllowed
from .models import AwareDatetime, Canonical, CanonicalTimelineEntry

REPLY_METHODS: tuple[str, ...] = (
    "get_reply_context",
    "send_customer_reply",
    "find_customer_reply",
)
#: What the helpdesk reports about a stored message; ``unknown`` when it reports nothing.
DeliveryState = Literal["sent", "read", "received", "failed", "unknown"]


class ReplyNotPossibleError(ValidationAdapterError):
    """There is no safe place to send a reply to; nothing was sent. ``reason`` is a short label
    (``no_thread``, ``several_threads``, ``channel_not_allowed`` ...)."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"a customer reply is not possible: {reason}")
        self.reason = reason


def reply_match_hash(text: str) -> str:
    """Hash used to recognise a sent message: Unicode NFC and collapsed whitespace, because a
    helpdesk may re-wrap lines. The approval itself is bound to the exact text."""
    normal = " ".join(unicodedata.normalize("NFC", text).split())
    return hashlib.sha256(normal.encode("utf-8")).hexdigest()


class ReplyDisplay(Canonical):
    """For the approver's screen only: never logged, stored or returned to a model."""

    recipient: str = Field(default="", repr=False)
    sender: str = Field(default="", repr=False)
    #: The helpdesk installation, for example its account id.
    system: str = Field(default="", repr=False)
    #: Subject of the message that would be sent (e-mail).
    subject: str = Field(default="", repr=False)


#: ``ConnectionFacts.address`` of an emulator that runs inside this process.
IN_PROCESS = "in-process"


class ConnectionFacts(Canonical):
    """What the adapter is really connected to. Taken from the connection it uses, never from a
    configuration value: a configuration can say "emulator" and still point elsewhere."""

    #: The other end is the adapter's emulator, not a helpdesk.
    emulator: bool = False
    #: ``IN_PROCESS``, or the literal IP address of the other end; a host name proves nothing.
    address: str = Field(default="", max_length=64)


class ReplyContext(Canonical):
    """Where a reply would go and the exact conversation state it would answer."""

    ticket_id: str
    thread_ref: str
    channel: Literal["email", "chat", "web", "phone", "api", "other"]
    #: Opaque id of the one recipient (never an e-mail address).
    recipient_ref: str
    version_token: str
    context_token: str
    #: The newest message of the thread: a reply sent now comes after it.
    after_message_ref: str
    #: A test system **and** a recipient on the adapter's test allowlist; fail closed.
    is_test_target: bool = False
    #: Why the adapter calls the system a test system, as a short label for the audit trail
    #: (``test_system:sandbox``). Never an address or a name.
    test_target_basis: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")
    #: ``None``: unknown, which counts as a real helpdesk.
    connection: ConnectionFacts | None = None
    #: The customer, as in the ticket bundle's ``requester_ref`` (erasure requests use it).
    requester_ref: str | None = None
    display: ReplyDisplay = Field(default_factory=ReplyDisplay, repr=False)
    acl_scope: str | None = None
    is_legal_or_billing_hold: bool = False
    subject: str = ""
    #: API 2.1: the number that people see, as in ``CanonicalTicketBundle.number``. The approver
    #: compares it with the helpdesk, where the id may not be shown.
    number: str | None = None
    #: The whole, untrimmed conversation including internal notes. For checks in code only.
    entries: list[CanonicalTimelineEntry] = Field(default_factory=list)
    #: API 2.1: ``CanonicalTicketBundle.customer_fields``. A reply may name what stands in them.
    customer_fields: list[tuple[str, str]] = Field(default_factory=list, repr=False)


class ReplyLookup(Canonical):
    ticket_id: str
    thread_ref: str
    match_hash: str
    after_message_ref: str


class ReplyRequest(Canonical):
    ticket_id: str
    thread_ref: str
    recipient_ref: str
    text: str = Field(min_length=1, repr=False)
    after_message_ref: str
    expected_version: str
    expected_context: str
    #: Local id for errors and logs; never part of the message.
    correlation_id: str
    #: The approval ends here. The adapter compares it with the current time directly before the
    #: post and refuses with ``ReplyNotPossibleError("approval_expired")``.
    not_after: AwareDatetime
    #: Refuse anything but a test target.
    test_only: bool = False
    #: Notes this installation wrote (see ``get_reply_context``).
    own_notes: tuple[str, ...] = ()

    def lookup(self) -> ReplyLookup:
        return ReplyLookup(
            ticket_id=self.ticket_id,
            thread_ref=self.thread_ref,
            match_hash=reply_match_hash(self.text),
            after_message_ref=self.after_message_ref,
        )


class ReplyRef(Canonical):
    message_ref: str
    thread_ref: str
    created_at: AwareDatetime
    delivery: DeliveryState = "unknown"
    already_existed: bool = False
    #: Somebody else wrote after the approved conversation and before this message was stored.
    crossed: bool = False
    #: The helpdesk stored another text than the one that was sent.
    text_changed: bool = False


@runtime_checkable
class CustomerReplyAdapter(Protocol):
    async def get_reply_context(
        self, ticket_id: str, own_notes: Collection[str] = ()
    ) -> ReplyContext: ...

    async def send_customer_reply(
        self, request: ReplyRequest, still_allowed: StillAllowed | None = None
    ) -> ReplyRef:
        """``still_allowed`` (API 2.1) is called directly before the post, after every wait and
        check. What it raises goes to the caller unchanged, and nothing is sent."""
        ...

    async def find_customer_reply(self, lookup: ReplyLookup) -> ReplyRef | None: ...
