"""The Mode B backend shared by all tools (ADR-007: no LLM call anywhere in this package).

Every adapter read and the note write go through the core's ``ToolGateway`` (allowlist, budget,
``ticket_id`` pinned per call, ``find_note_by_correlation_id`` before writing) and the shared
T-13 egress guard of this backend (token bucket, concurrency cap, adapter circuit breaker; H-01).
Note writes use the T-12 ``ExecutionLedger`` and ``WriteReconciler``; the T-14 ``OrgKillSwitch``
and ``SAF_AI_ENABLED`` decide whether AI writes are allowed. Identity comes only from the verified
``AuthContext``. Ticket text is normalised and PII-masked before it is returned or kept as
grounding evidence for the session.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
import weakref
from collections import deque
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast

from mcp.server.mcpserver.exceptions import ToolError
from saf_adapter_sdk import (
    AdapterCapabilities,
    AdapterError,
    CanonicalAuditEvent,
    CanonicalCustomerContext,
    CanonicalTicketBundle,
    CanonicalTimelineEntry,
    CapabilityNotSupportedError,
    NotFoundError,
    RateLimitError,
    TicketSystemAdapter,
    is_visible,
)
from saf_core import AuthContext, CoreSettings, OrgKillSwitch, env_forces_off
from saf_core.changes import ChangeDesk
from saf_core.dedup.engine import RULE_SUBJECT, DedupEngine, clean_subject
from saf_core.fsm.note import HEADER
from saf_core.fsm.persistence import RunStore
from saf_core.gateway.circuit_breaker import CircuitBreakerRegistry
from saf_core.gateway.egress import EgressGuard, EgressGuards
from saf_core.gateway.gateway import GatewayError, SessionScope, ToolGateway
from saf_core.gateway.own_notes import OwnNoteSearch, is_another_note, markers_in, nobody_can_tell
from saf_core.gateway.rate_limiter import RateLimiter
from saf_core.gone import CONFIRM_AFTER_SEC
from saf_core.guardrails.cut_text import RULES, TYPED, kinds_in, read_body, read_subject
from saf_core.guardrails.decoding import left_out, rule_text, shown
from saf_core.guardrails.normalize import as_typed, normalize
from saf_core.guardrails.pii_strip import mask, strip_pii
from saf_core.guardrails.prompt_boundary import (
    UNTRUSTED_EMAIL_TAG,
    detect_prompt_injection,
    wrap_untrusted,
)
from saf_core.guardrails.quoted import quoted_text
from saf_core.guardrails.rule_text import (
    FieldSignals,
    field_signals,
    for_rules,
    has_cut_text,
    names_a_secret,
)
from saf_core.guardrails.sla_math import (
    SlaInput,
    calculate_sla_and_rules,
    text_rules_complete,
)
from saf_core.guardrails.text_rules import TEXT_RULE_LIMIT
from saf_core.knowledge.engine import KnowledgeEngine
from saf_core.memory.earlier import EarlierCases
from saf_core.models import SlaFacts
from saf_core.policy.engine import TICKET_UNREADABLE, topic_risk
from saf_core.policy.topics import detect_stop_topics, guess_topic
from saf_core.reliability import (
    AuditTrailWriter,
    ExecutionLedger,
    HumanQueue,
    KeyParts,
    ReconcileSettings,
    StepKey,
    WriteReconciler,
    idempotency_key,
    payload_hash,
)
from saf_core.replies import ReplyDesk
from saf_storage_sqlite import Database

from .chat_identity import ChatIdentity
from .company_rules import CompanyRule
from .gone import OwnWork, end_open_work, own_work
from .models import TicketStage
from .names import NameCache, Names
from .other_tickets import OtherTickets

if TYPE_CHECKING:
    from .attachments import AttachmentDesk
    from .pictures import PictureDesk
    from .tools_search import SearchDesk
    from .tools_sources import SourceDesk

log = logging.getLogger(__name__)
#: What the client does when a tool failed unexpectedly: the ticket must reach a person (#58).
ASK_PERSON = (
    "this ticket needs a person: call write_note with kind handover and tell the "
    "engineer; do not answer it yourself"
)
#: Changes whenever the note workflow changes, so a new workflow writes a new note (FR-10-06).
WORKFLOW_VERSION = "saf-mcp-note-v1"
#: Append the old value when ``WORKFLOW_VERSION`` changes: after a restore the notes of these
#: versions are told apart by the message they answer (``saf_core.gateway.own_notes``).
EARLIER_VERSIONS: tuple[str, ...] = ()
#: The ends of the markers of a warning and of an engineer note.
WARNING_SUFFIX = ".warn"
ENGINEER_SLOT = ".eng."
#: The ledger action type of a Mode B note (H-01); Mode A uses ``internal_note``.
MCP_ACTION_TYPE = "mcp_internal_note"
UNTRUSTED_NOTE_TAG = "untrusted_ticket_note"
UNTRUSTED_ATTACHMENT_TAG = "untrusted_attachment_name"
UNTRUSTED_AUDIT_TAG = "untrusted_audit_value"
KNOWLEDGE_TTL_SEC = 15 * 60
_RISK = {"LOW": 0, "MEDIUM": 1, "HIGH": 2}
Visibility = Literal["public", "internal"]
T = TypeVar("T")
_EVIDENCE_PER_TICKET = 64
_EVIDENCE_KNOWLEDGE = 128


def utc_now() -> datetime:
    return datetime.now(UTC)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _messages(bundle: CanonicalTicketBundle) -> list[CanonicalTimelineEntry]:
    """Customer and staff messages, oldest first; notes (ours or a human's) are not messages."""
    found = [e for e in bundle.entries if e.kind in ("client", "staff") and not e.is_agent_action]
    return sorted(found, key=lambda e: (e.created_at, e.entry_id))


def is_own_note(text: str, is_agent_action: bool = False) -> bool:
    """A note this server (or another Support Agent) wrote, or a pasted copy of one: never
    grounding evidence, or a proposal could cite what an earlier proposal invented."""
    return is_agent_action or HEADER in text


def _human_notes(bundle: CanonicalTicketBundle) -> list[CanonicalTimelineEntry]:
    notes = [e for e in bundle.entries if e.kind == "internal_note"]
    return [e for e in notes if not is_own_note(e.body, e.is_agent_action)]


def last_message_hash(bundle: CanonicalTicketBundle) -> str:
    """Hash of the newest customer/staff message's ``entry_id`` (the same on every laptop). The
    body does not count: the adapter may cut it to a bundle-dependent length, which would give
    the same message a new id and a second note (T-12 review R6 nit, as in Mode A)."""
    messages = _messages(bundle)
    if not messages:
        return sha256(f"{bundle.ticket_id}\n{bundle.created_at.isoformat()}")
    return _message_hash(messages[-1])


def _message_hash(message: CanonicalTimelineEntry) -> str:
    return sha256(f"entry\n{message.entry_id}")


def correlation_id_for_ticket(
    ticket_id: str, last_msg_hash: str, workflow_ver: str = WORKFLOW_VERSION
) -> str:
    """``sha256(ticket_id + last_msg_hash + workflow_ver)`` (FR-10-06), as a note anchor."""
    return "saf-" + sha256(f"{ticket_id}:{last_msg_hash}:{workflow_ver}")[:32]


def _same_engineer_note(suffix: str, body: str) -> Callable[[str], bool | None]:
    """The end of the marker is a hash of the text, so the marker decides if the note shows exactly
    one. With several, one of them was copied. Then, or without a marker, the whole text must be
    there, maybe with lines that somebody added below it. The beginning of a line is not enough:
    that would lose a shorter note."""

    def lines(text: str) -> list[str]:
        return [" ".join(line.split()) for line in text.splitlines() if line.strip()]

    mine = lines(body)

    def is_same(text: str) -> bool:
        markers = markers_in(text)
        if len(markers) == 1:
            return markers.pop().endswith(suffix)
        return lines(text)[: len(mine)] == mine

    return is_same


def _unmarked(suffix: str, body: str) -> Callable[[str], bool | None]:
    if suffix == WARNING_SUFFIX:
        return is_another_note
    return (
        _same_engineer_note(suffix, body) if suffix.startswith(ENGINEER_SLOT) else nobody_can_tell
    )


def own_note_search(
    bundle: CanonicalTicketBundle, marker: str, suffix: str, body: str
) -> OwnNoteSearch:
    """G-09: this note about the newest message, whatever version of the program wrote it."""
    messages = _messages(bundle)
    newest = messages[-1] if messages else None
    mine = last_message_hash(bundle)

    def other_markers(now: CanonicalTicketBundle, _tenants: Collection[str]) -> set[str]:
        """The markers of the chat are the same for every tenant."""
        hashes = {last_message_hash(now), *(_message_hash(m) for m in _messages(now))} - {mine}
        found = {correlation_id_for_ticket(now.ticket_id, h) for h in hashes}
        for version in EARLIER_VERSIONS:
            found |= {correlation_id_for_ticket(now.ticket_id, h, version) for h in hashes}
        return {anchor + suffix for anchor in found} - {marker}

    unmarked = _unmarked(suffix, body)
    if newest is None:
        return OwnNoteSearch(None, bundle.created_at, other_markers, unmarked)
    return OwnNoteSearch(newest.entry_id, newest.created_at, other_markers, unmarked)


def note_payload_hash(ticket_id: str, marker: str) -> str:
    """The ledger payload of a Mode B note: action, ticket, workflow and marker — not the body,
    so another proposal for the same marker returns the existing note instead of a payload
    mismatch (one note per marker, T-10; as Mode A, T-12 §13)."""
    payload = {
        "action_type": MCP_ACTION_TYPE,
        "ticket_id": ticket_id,
        "workflow_ver": WORKFLOW_VERSION,
        "marker": marker,
    }
    return payload_hash(payload)


def clean_text(text: str) -> str:
    """Normalise first (HTML entities, markup), then mask: masking sees what the reader sees."""
    return mask(normalize(text))


def typed_text(text: str) -> str:
    """As ``clean_text``, but a character reference stays as the customer typed it (issue #80)."""
    return shown(as_typed(text)).text


def entry_text(
    bundle: CanonicalTicketBundle, entry: CanonicalTimelineEntry, limit: int
) -> tuple[str, tuple[str, ...]]:
    """Normalised, masked, length-capped text inside its XML boundary, plus the redaction kinds."""
    text, kinds = masked_text(bundle, entry)
    return capped_text(entry, text, limit), kinds


def masked_text(
    bundle: CanonicalTicketBundle, entry: CanonicalTimelineEntry
) -> tuple[str, tuple[str, ...]]:
    """Not for a tool result: without its boundary and without a limit."""
    stripped = shown(read_body(bundle, entry, TYPED))
    return stripped.text, tuple(dict.fromkeys([*stripped.kinds, *kinds_in(stripped.text)]))


def capped_text(entry: CanonicalTimelineEntry, masked: str, limit: int) -> str:
    text = masked
    if len(text) > limit:
        least = "at least " if has_cut_text([masked]) else ""  # nobody counted what was cut before
        text = text[:limit] + f" [cut: {least}{len(masked) - limit} characters omitted]"
    tag = UNTRUSTED_EMAIL_TAG if entry.kind == "client" else UNTRUSTED_NOTE_TAG
    return wrap_untrusted(text, tag)


#: For a missing ticket and for one outside the scopes, without the difference (issue #131). The
#: help is the same too: only the administrator can find out which of the two it was.
TICKET_NOT_SHOWN = (
    "this ticket was not found, or you may not see it. If the engineer can open it in the "
    "helpdesk, the setting mcp.acl_scopes may be wrong: the administrator finds the reason in "
    "the server's log and audit trail"
)
#: Added to it where the search is on, also for both cases.
LOOK_UP_NUMBER = (
    ". If the engineer gave a number, look it up with find_tickets: the id can be another one"
)
#: Only for a ticket that this engineer worked on before.
TICKET_GONE = (
    "this ticket is no longer available to you: it was deleted or moved, or your access ended. "
    "Nothing was written or sent now. {ended} Tell the engineer and stop work on it."
)


#: The tool of the current call, for the audit trail.
CURRENT_TOOL: ContextVar[str | None] = ContextVar("current_tool", default=None)
#: Issue #66. It does not say which tickets are allowed.
NOT_IN_ALLOWLIST = "TICKET_NOT_IN_TEST_ALLOWLIST"
NOT_IN_ALLOWLIST_TEXT = (
    "this server is set up for a test and may not open this ticket. Do not try again and do not "
    "try other ids; tell the engineer"
)
#: Issue #164. To move on, Claude has to open the other ticket, where the engineer can see it.
OTHER_TICKET_IS_OPEN = (
    "This call wrote nothing on ticket {asked}: this ticket chat is open for ticket {opened} and "
    "writes only there. If {asked} is only related, such as a probable duplicate, write nothing "
    "on it: name it in your answer on {opened}. Only if the engineer has asked to work on {asked}: "
    "call read_ticket for it with open_for_writing true, then write again. If you are not sure, "
    "ask the engineer. If an earlier write on {asked} ended with UNKNOWN_OUTCOME, it may have "
    "arrived: tell the engineer, and after opening {asked} again follow that call's next_step. If "
    "nobody moved to {opened} in this chat, another chat uses the same server process."
)
#: Added while no read has shown which ticket the engineer typed in the prompt.
TYPED_NOT_READ = (
    " No read has shown ticket {opened} in this chat yet. If {asked} is the id of the ticket with "
    "the number {opened}, call read_ticket for {asked} first, without open_for_writing."
)
#: The typed text is this ticket's id, but people see another number.
NOT_CONFIRMED = (
    "The engineer typed {typed}. This ticket has {typed} as its internal id, but its number is "
    "{number}, so it may be the ticket of another customer. Nothing can be written before you ask "
    "the engineer which ticket they mean. If they mean the ticket with the number {typed}, find "
    "it by its number and read it; if no tool finds it, ask for its internal id. If they confirm "
    "this one, call read_ticket with open_for_writing true."
)
NOW_WRITING = "This chat now writes to ticket {ticket}. Say so to the engineer."
#: What a read does to the open ticket: opens the first one, or moves on because the engineer asked.
ChatStep = Literal["start", "move"]
#: In the audit trail in place of a text that is no id, which may be about a customer. Helpdesk ids
#: are digits, and shorter than a card number [proposed].
NOT_AN_ID = "not a ticket id"
_ID_FORM = re.compile(r"[0-9]{1,15}")


def _id_for_audit(typed: str) -> str:
    return typed if _ID_FORM.fullmatch(typed) else NOT_AN_ID


def tool_error(code: str, detail: str = "") -> ToolError:
    """A tool failure with a stable code; never the adapter's message (it may hold ticket text)."""
    return ToolError(f"{code}: {detail}" if detail else code)


@dataclass(frozen=True)
class TicketView:
    """One ticket as the tools see it (read once per tool call through the gateway)."""

    #: The texts of a ticket are in no ``repr``, so an error message cannot show them.
    bundle: CanonicalTicketBundle = field(repr=False)
    gateway: ToolGateway
    redactions: tuple[str, ...]
    client_text: str = field(repr=False)  # normalised + masked customer messages (incl. subject)
    thread_text: str = field(repr=False)  # normalised + masked subject and messages
    #: Everything the read tools may show of this ticket, normalised and masked: the thread,
    #: internal notes and attachment names (grounding evidence).
    evidence_text: str = field(repr=False)
    prompt_injection: bool
    correlation_id: str
    #: Why the rules do not see the whole ticket: a person decides (issue #58). ``None``: they do.
    rules_gap: str | None = None
    #: The form fields that the customer filled in: masked label and value (issue #141).
    form_fields: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    #: Other filled fields: internal, or the connector cannot tell.
    has_other_fields: bool = False
    #: What the custom fields say; no tool shows it (issue #171).
    fields: FieldSignals = FieldSignals()
    #: For more stop topics only: the customer's text with the mail headers that were left out of
    #: it (issue #179). No tool shows it.
    quoted_text: str = field(default="", repr=False)
    #: Normalising it raised an error: no text at all, every write only asks a person.
    unreadable: bool = False
    #: What was already read for this call: several parts of one answer need the same.
    _read: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    async def once(self, name: str, read: Callable[[], Awaitable[Any]]) -> Any:
        if name not in self._read:
            self._read[name] = await read()
        return self._read[name]


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, list | tuple):
        return [s for v in value for s in _strings(v)]
    return []


@dataclass
class SessionEvidence:
    """Masked texts the tools returned in this process: what a proposal may be grounded on."""

    tickets: dict[str, deque[str]] = field(default_factory=dict)
    knowledge: deque[str] = field(default_factory=lambda: deque(maxlen=_EVIDENCE_KNOWLEDGE))
    #: What internal sources said while this ticket was discussed.
    internal: dict[str, deque[str]] = field(default_factory=dict)

    def add(self, ticket_id: str, text: str) -> None:
        self.tickets.setdefault(ticket_id, deque(maxlen=_EVIDENCE_PER_TICKET)).append(text)

    def add_strings(self, ticket_id: str, value: object) -> None:
        """Every string in a tool result (already masked) becomes evidence for the ticket."""
        self.add(ticket_id, "\n".join(_strings(value)))

    def add_internal(self, ticket_id: str, text: str) -> None:
        self.internal.setdefault(ticket_id, deque(maxlen=_EVIDENCE_PER_TICKET)).append(text)

    def for_note(self, ticket_id: str) -> str:
        """A note may also rest on internal sources; a customer reply may not."""
        return "\n".join([self.for_ticket(ticket_id), *self.internal.get(ticket_id, ())])

    def for_ticket(self, ticket_id: str) -> str:
        return "\n".join([*self.tickets.get(ticket_id, ()), *self.knowledge])


#: More of a form is not shown: the engineer reads it in the helpdesk.
MAX_FORM_FIELDS = 20
MAX_FIELD_CHARS = 200
#: Only so much of a long value is masked; masking is slow.
_FIELD_READ = 2000


def _form_field(name: str, label: str, value: str) -> tuple[str, str]:
    """On one line: a line break could imitate the next field. Masked before it is cut."""
    hidden = names_a_secret(name, label)
    text = "[hidden: a secret]" if hidden else " ".join(typed_text(value[:_FIELD_READ]).split())
    more = len(text) > MAX_FIELD_CHARS or len(value) > _FIELD_READ
    return typed_text(label), text[:MAX_FIELD_CHARS] + (" [cut]" if more else "")


def _form_fields(bundle: CanonicalTicketBundle) -> tuple[tuple[str, str], ...]:
    whole = bundle.untrimmed or bundle
    given = [
        (n, label, whole.custom_fields.get(n)) for n, label in whole.customer_field_labels.items()
    ]
    filled = [(n, label, value) for n, label, value in given if value and value.strip()]
    return tuple(_form_field(*one) for one in filled[:MAX_FORM_FIELDS])


def _has_other_fields(bundle: CanonicalTicketBundle) -> bool:
    whole = bundle.untrimmed or bundle
    filled = [name for name, value in whole.custom_fields.items() if value.strip()]
    shown = whole.customer_field_labels
    return len(filled) > MAX_FORM_FIELDS or any(name not in shown for name in filled)


async def _bundle_or_none(gateway: ToolGateway) -> CanonicalTicketBundle | None:
    try:
        return cast(CanonicalTicketBundle, await gateway.read("get_ticket_bundle"))
    except NotFoundError:
        return None


def _check_same_id(asked: str, found: str) -> None:
    """After a merge the helpdesk may answer with the other ticket. Files, notes, replies and what
    was shown are kept per id, so they need the same one. Only for a ticket that may be seen."""
    if found != asked:
        text = f"the helpdesk calls this ticket {found}; use that id"
        raise tool_error("OTHER_TICKET_ID", text)


def _unreadable_view(bundle: CanonicalTicketBundle, gateway: ToolGateway) -> TicketView:
    marker = correlation_id_for_ticket(bundle.ticket_id, last_message_hash(bundle))
    return TicketView(bundle, gateway, (), "", "", "", False, marker, unreadable=True)


@dataclass(frozen=True)
class _Signals:
    """What the rules read: the whole ticket, not the part that fits the size cap (issue #58)."""

    client_text: str
    redactions: tuple[str, ...]
    prompt_injection: bool
    gap: str | None
    fields: FieldSignals


def _signals(bundle: CanonicalTicketBundle) -> _Signals:
    whole, gap = for_rules(bundle)
    messages = _messages(whole)
    client = [rule_text(e.body) for e in messages if e.kind == "client"]
    stripped = strip_pii("\n".join([rule_text(clean_subject(whole.subject)), *client]))
    names = [a.filename for a in whole.attachments]  # attacker-chosen text too
    raw = "\n".join([whole.subject, *(e.body for e in messages), *names])
    decoded = "\n".join(rule_text(name) for name in names)
    headers = "\n".join(left_out(e.body) for e in messages)
    injection = any(detect_prompt_injection(t) for t in (raw, decoded, headers, stripped.text))
    kinds = tuple(dict.fromkeys([*stripped.kinds, *strip_pii(headers).kinds]))
    return _Signals(stripped.text, kinds, injection, gap, field_signals(bundle))


def _ticket_view(bundle: CanonicalTicketBundle, gateway: ToolGateway) -> TicketView:
    """Normalised, masked texts of one ticket and its deterministic correlation id."""
    messages = _messages(bundle)
    subject = read_subject(bundle, RULE_SUBJECT)
    thread = [f"[{e.kind}] {read_body(bundle, e, RULES)}" for e in messages]
    stripped_thread = strip_pii("\n".join([f"Subject: {subject}", *thread]))
    notes = [f"[note] {read_body(bundle, e, RULES)}" for e in _human_notes(bundle)]
    files = [f"[attachment] {rule_text(a.filename)}" for a in bundle.attachments]
    signals = _signals(bundle)
    form = _form_fields(bundle)
    fields = [f"[form field] {label}: {value}" for label, value in form]
    return TicketView(
        bundle=bundle,
        gateway=gateway,
        redactions=tuple(
            dict.fromkeys(
                [
                    *stripped_thread.kinds,
                    *kinds_in(stripped_thread.text),
                    *signals.redactions,
                    *signals.fields.redactions,
                ]
            )
        ),
        client_text=signals.client_text,
        thread_text=stripped_thread.text,
        evidence_text=strip_pii("\n".join([stripped_thread.text, *fields, *notes, *files])).text,
        prompt_injection=(
            signals.prompt_injection
            or signals.fields.prompt_injection
            or detect_prompt_injection(stripped_thread.text)
        ),
        correlation_id=correlation_id_for_ticket(bundle.ticket_id, last_message_hash(bundle)),
        rules_gap=signals.gap,
        form_fields=form,
        has_other_fields=_has_other_fields(bundle),
        fields=signals.fields,
        quoted_text=quoted_text(for_rules(bundle)[0]),
    )


@dataclass
class McpBackend:
    adapter: TicketSystemAdapter
    db: Database
    settings: CoreSettings
    auth: AuthContext
    #: H-10: helpdesk status id -> stage of the support chat. ``None`` (default): no chat.
    chat_stages: Mapping[str, TicketStage] | None = None
    #: Issue #164, ``mcp.support_chat.write_only_to_open_ticket``.
    write_only_to_open_ticket: bool = True
    #: The ticket that the chat of this process was opened for last. ``None``: no chat was opened.
    open_chat_ticket: str | None = None
    #: What the engineer typed in the prompt, until a read shows which ticket it is.
    typed_ticket: str | None = None
    #: The last open ticket whose id a read has confirmed, for the audit record of a move.
    last_open_id: str | None = None
    #: The prompt has replaced an open or typed ticket, and no record says so yet.
    typed_replaced: bool = False
    #: Issue #66, ``mcp.test_ticket_allowlist``: for test runs only. ``None``: no limit.
    test_ticket_allowlist: frozenset[str] | None = None
    #: Issue #167: for the text of the part ``guide`` only; no check may read them.
    company_rules: Sequence[CompanyRule] = ()
    #: ``mcp.handover_draft``: may the hand-over note show the unapproved draft reply?
    handover_draft: bool = False
    #: ``mcp.max_handover_notes`` (issue #113).
    max_handover_notes: int = 5
    #: ``mcp.colleague_recent_min`` (H-22).
    colleague_recent_min: int = 60
    now: Callable[[], datetime] = utc_now
    evidence: SessionEvidence = field(default_factory=SessionEvidence)
    #: T-14 Org AI Kill-Switch (hot reload, fail closed); without a file the value loaded at
    #: start applies. ``SAF_AI_ENABLED`` can switch AI off in both cases (H-01).
    kill_switch: OrgKillSwitch | None = None
    environ: Callable[[], Mapping[str, str]] = lambda: os.environ
    #: The local knowledge index is re-synced from the helpdesk after this many seconds.
    knowledge_ttl_sec: float = KNOWLEDGE_TTL_SEC
    monotonic: Callable[[], float] = time.monotonic
    #: Before the second read that confirms that a ticket is gone.
    confirm_gone_sec: float = CONFIRM_AFTER_SEC
    #: T-13 egress guards (H-01): replace before the first tool call; default: the in-process
    #: token bucket from the adapter's ``rate_limit_profile`` and a private breaker registry.
    rate_limiter: RateLimiter | None = None
    egress_breakers: CircuitBreakerRegistry[str] | None = None
    #: H-07: preparing customer replies. ``None`` (default): the reply tools do not exist.
    replies: ReplyDesk | None = None
    #: Issue #102: proposing ticket changes. ``None`` (default): only the plan is noted.
    changes: ChangeDesk | None = None
    #: H-13: customer attachments. ``None`` (default): the attachment tools do not exist.
    attachments: AttachmentDesk | None = None
    #: Issue #261: single released pictures. ``None`` (default): every picture is refused.
    pictures: PictureDesk | None = None
    #: H-16: ticket search. ``None`` (default): its tools do not exist.
    ticket_search: SearchDesk | None = None
    #: Internal sources of this computer. ``None`` (default): their tool does not exist.
    sources: SourceDesk | None = None
    #: H-16: text of tickets this server showed, which must not get into another ticket's reply.
    other_tickets: OtherTickets = field(default_factory=OtherTickets)
    #: Issue #155: what the ids of groups, statuses, priorities and categories mean.
    name_cache: NameCache = field(default_factory=NameCache)
    #: G-05: what is recorded with each note, reply and proposed change.
    identity: ChatIdentity = field(default_factory=ChatIdentity)

    def __post_init__(self) -> None:
        self.store = RunStore(self.db)
        self.dedup = DedupEngine(self.db, self.settings.policy.cluster_rule)
        #: H-02, ``core.memory``. ``None`` (default): nothing is kept or shown.
        self.memory = EarlierCases.of(self.db, self.settings.memory, lambda: self.now())
        #: T-12 ledger; its clock is this backend's ``now`` (injected in tests).
        self.ledger = ExecutionLedger(self.db, clock=lambda: self.now())
        self._egress: EgressGuards | None = None
        self._knowledge_synced_at: float | None = None
        self._knowledge_lock = asyncio.Lock()
        #: Weak values: a lock lives only while a call holds or waits for it (bounded map).
        self._marker_locks: weakref.WeakValueDictionary[str, asyncio.Lock] = (
            weakref.WeakValueDictionary()
        )

    def marker_lock(self, key: str) -> asyncio.Lock:
        """One write at a time per note marker in this process (parallel identical calls)."""
        lock = self._marker_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._marker_locks[key] = lock
        return lock

    def about_answer(self, record: Mapping[str, object]) -> Mapping[str, object]:
        return self.identity.fields(self, record)

    def answer_audit(self) -> AuditTrailWriter:
        """For the records of what the model wrote."""
        return AuditTrailWriter(self.db, about=self.about_answer)

    # ------------------------------------------------------------------ ledger
    def note_step_key(self, ticket_id: str, marker: str) -> StepKey:
        """The T-12 ledger step of one note marker (H-01)."""
        tenant = self.auth.tenant_id
        parts = KeyParts(tenant, ticket_id, marker, WORKFLOW_VERSION, MCP_ACTION_TYPE)
        return StepKey(tenant, idempotency_key(parts), 0)

    def reconciler(
        self, caps: AdapterCapabilities, human_queue: HumanQueue | None = None
    ) -> WriteReconciler:
        """The shared read-after-timeout rules with the adapter's window and abort support.
        Mode B never sleeps through the backoff: it calls ``reconcile_once`` (H-01)."""
        settings = ReconcileSettings.from_capabilities(caps)
        return WriteReconciler(self.ledger, settings, human_queue=human_queue)

    # ------------------------------------------------------------------ gateway
    async def egress(self) -> EgressGuard:
        """The adapter/tenant limits shared by every tool call of this backend (T-13)."""
        if self._egress is None:
            caps = await self.adapter.get_capabilities()
            if self._egress is None:  # re-checked after the await: concurrent first calls share
                self._egress = EgressGuards(
                    caps.rate_limit_profile,
                    limiter=self.rate_limiter,
                    breakers=self.egress_breakers,
                )
        return self._egress.for_key(self.auth.tenant_id)

    async def guarded(self, op: Callable[[], Awaitable[T]]) -> T:
        return await (await self.egress()).call(op)

    async def names(self) -> Names | None:
        ask = self.adapter.list_directory_and_acl
        return await self.name_cache.read(self.monotonic(), lambda: self.guarded(ask))

    async def gateway(
        self, ticket_id: str, visibility: Visibility | None = None, top_k: int | None = None
    ) -> ToolGateway:
        knowledge = KnowledgeEngine(self.db)
        if top_k is not None:
            knowledge.max_hits = top_k
        scope = SessionScope(
            auth=self.auth,
            ticket_id=ticket_id,
            reference_time=self.now(),
            budget=self.settings.budget(),
            knowledge_visibility=visibility or self.settings.knowledge_visibility,
            egress=await self.answered(self.egress),
        )
        return ToolGateway(self.adapter, knowledge, scope)

    def narrow_visibility(self, requested: Visibility) -> Visibility:
        """The client may only narrow the configured visibility, never widen it."""
        both_internal = requested == "internal" and self.settings.knowledge_visibility == "internal"
        return "internal" if both_internal else "public"

    async def ensure_knowledge(self) -> None:
        """Sync when the index is older than ``knowledge_ttl_sec``; concurrent callers wait for the
        same sync, a failed sync is retried by the next call."""
        async with self._knowledge_lock:
            synced = self._knowledge_synced_at
            if synced is not None and self.monotonic() - synced < self.knowledge_ttl_sec:
                return
            try:
                items = await self.guarded(self.adapter.list_knowledge)
            except (AdapterError, GatewayError) as exc:
                raise tool_error("KNOWLEDGE_SYNC_FAILED", type(exc).__name__) from None
            KnowledgeEngine(self.db).sync(self.auth.tenant_id, items)
            self._knowledge_synced_at = self.monotonic()

    # ------------------------------------------------------------------ ticket reads
    async def read(
        self, gateway: ToolGateway, tool: str, args: dict[str, Any] | None = None
    ) -> Any:
        return await self.answered(lambda: gateway.read(tool, args))

    async def answered(self, op: Callable[[], Awaitable[T]]) -> T:
        """An adapter call whose failure reaches the client as a code, never as its message."""
        try:
            return await op()
        except GatewayError as exc:
            raise tool_error(exc.code) from None
        except RateLimitError as exc:  # local token bucket / daily quota, or the helpdesk's 429
            raise tool_error("RATE_LIMITED", type(exc).__name__) from None
        except AdapterError as exc:
            raise tool_error(getattr(exc, "code", "ADAPTER_ERROR"), type(exc).__name__) from None

    async def open_ticket(self, ticket_id: str, step: ChatStep | None = None) -> TicketView:
        """For the read tools: a ticket that cannot be processed is an error for a person. It is
        the open ticket all the same, or its hand-over would be refused."""
        view = await self.open_for_write(ticket_id)
        self._recognise_typed(view.bundle)
        if step == "move" or (step == "start" and self.open_chat_ticket is None):
            self.move_chat(view.bundle.ticket_id, "open_for_writing_set")
        if view.unreadable:
            raise tool_error(TICKET_UNREADABLE.upper(), ASK_PERSON)
        return view

    async def open_for_write(self, ticket_id: str) -> TicketView:
        """For the write tools: the view of such a ticket has no text and lets the Policy Gate
        write a warning for a person (issue #58)."""
        self._require_test_ticket(ticket_id)
        gateway = await self.gateway(ticket_id)
        bundle = await self._visible_bundle(ticket_id, gateway)
        try:
            view = _ticket_view(bundle, gateway)
        except Exception as exc:  # noqa: BLE001 - whatever it is, a person gets the ticket
            log.error("ticket could not be processed: %s", type(exc).__name__)
            return _unreadable_view(bundle, gateway)
        if view.prompt_injection and self.memory is not None:
            self.memory.forget(self.auth.tenant_id, bundle.ticket_id)
        self.evidence.add(ticket_id, view.evidence_text)
        return view

    def type_ticket(self, typed: str) -> None:
        """The prompt: what the engineer typed is the id, or the number that people see. No audit
        record yet: the text may be anything, and nothing can be written before a read shows it."""
        self.typed_replaced |= self.open_chat_ticket not in (None, typed)
        self.open_chat_ticket = self.typed_ticket = typed

    def _recognise_typed(self, bundle: CanonicalTicketBundle) -> None:
        """The first read that shows the typed ticket tells its id. People type the number, so the
        id counts only where the helpdesk has no other number: the ticket with that id can be the
        one of another customer."""
        if self.typed_ticket is None or self.typed_ticket != (bundle.number or bundle.ticket_id):
            return
        if self.typed_replaced and self.last_open_id != bundle.ticket_id:
            self._record_move("engineer_typed", bundle.ticket_id)
        self._open_chat(bundle.ticket_id)

    def move_chat(self, ticket_id: str, reason: str) -> None:
        """``ticket_id`` is the open ticket from now on (issue #164)."""
        if self.typed_ticket is not None or self.open_chat_ticket not in (None, ticket_id):
            self._record_move(reason, ticket_id)
        self._open_chat(ticket_id)

    def _open_chat(self, ticket_id: str) -> None:
        self.open_chat_ticket = self.last_open_id = ticket_id
        self.typed_ticket, self.typed_replaced = None, False

    def _record_move(self, reason: str, ticket_id: str) -> None:
        """Without the ticket before, if no read has confirmed one."""
        before = None if self.last_open_id == ticket_id else self.last_open_id
        self._record_access("open_ticket_changed", reason, ticket_id, previous=before)

    @property
    def usual_extras(self) -> tuple[str, ...]:
        """Parts that every plain ``read_ticket`` also shows here. Without the chat nobody asks for
        a guide, so the company's rules come with the ticket (issue #250)."""
        if self.chat_stages is not None:
            return ("stage",)
        return ("guide",) if self.company_rules else ()

    def not_confirmed(self, bundle: CanonicalTicketBundle) -> str | None:
        """Why this ticket, whose id the engineer has typed, is not the open one yet."""
        typed = self.typed_ticket
        if not self.write_only_to_open_ticket or typed is None or typed != bundle.ticket_id:
            return None
        return NOT_CONFIRMED.format(typed=typed, number=bundle.number)

    async def open_to_write(self, ticket_id: str) -> TicketView:
        """``open_for_write`` for the open ticket only (issue #164)."""
        self.require_open_ticket(ticket_id)
        view = await self.open_for_write(ticket_id)
        self._recognise_typed(view.bundle)
        problem = self.not_confirmed(view.bundle)
        if problem is not None:
            known = _id_for_audit(ticket_id)
            self._record_access(
                "write_to_other_ticket_refused", "typed_ticket_not_confirmed", known
            )
            raise tool_error("TICKET_NOT_CONFIRMED", problem)
        # Again after the read: a call at the same time may have opened another ticket meanwhile.
        self.require_open_ticket(view.bundle.ticket_id)
        return view

    def _require_test_ticket(self, ticket_id: str) -> None:
        """Before any request to the helpdesk. The record is all that a test run sees of it."""
        allowed = self.test_ticket_allowlist
        if allowed is None or ticket_id in allowed:
            return
        asked = _id_for_audit(ticket_id)
        self._record_access("ticket_refused", "test_ticket_allowlist", asked, NOT_IN_ALLOWLIST)
        raise tool_error(NOT_IN_ALLOWLIST, NOT_IN_ALLOWLIST_TEXT)

    def require_open_ticket(self, ticket_id: str) -> None:
        """Before a write reads anything (issue #164): the ticket chat writes only to its ticket."""
        self._require_test_ticket(ticket_id)
        opened = self.open_chat_ticket
        if not self.write_only_to_open_ticket or opened is None or opened == ticket_id:
            return
        # The id that the model typed is left out: it may be any text.
        known = opened if self.typed_ticket is None else _id_for_audit(opened)
        self._record_access("write_to_other_ticket_refused", "other_ticket_is_open", known)
        whole = OTHER_TICKET_IS_OPEN + ("" if self.typed_ticket is None else TYPED_NOT_READ)
        text = whole.format(asked=ticket_id, opened=opened)
        raise tool_error("OTHER_TICKET_IS_OPEN", text)

    async def _visible_bundle(self, ticket_id: str, gateway: ToolGateway) -> CanonicalTicketBundle:
        """The one place where every tool learns that it gets no ticket. A ticket outside the
        scopes gives the same answer as a missing one, so nobody learns which ids exist."""

        own = None

        async def read() -> CanonicalTicketBundle | None:
            nonlocal own
            bundle = await _bundle_or_none(gateway)
            if not self._is_shown(bundle):
                own = self._own_work(ticket_id)
            if own is None:
                return bundle
            await asyncio.sleep(self.confirm_gone_sec)  # one failed read proves nothing
            gateway.forget_reads()
            return await _bundle_or_none(gateway)

        bundle = await self.answered(read)
        if bundle is not None and self._is_shown(bundle):
            same = self.typed_ticket is None or bundle.number in (None, bundle.ticket_id)
            if same and ticket_id == self.open_chat_ticket != bundle.ticket_id:
                self.move_chat(bundle.ticket_id, "merged")
            _check_same_id(ticket_id, bundle.ticket_id)
            self.identity.read(ticket_id, bundle.version_token)
            return bundle
        self._record_not_shown(None if bundle is None else bundle.ticket_id)
        if own is None:
            look_up = "" if self.ticket_search is None else LOOK_UP_NUMBER
            raise tool_error("NOT_FOUND", TICKET_NOT_SHOWN + look_up)
        raise tool_error("NOT_FOUND", TICKET_GONE.format(ended=self._ended(ticket_id, own)))

    def _is_shown(self, bundle: CanonicalTicketBundle | None) -> bool:
        return bundle is not None and is_visible(bundle.acl_scope, self.auth.acl_scopes)

    def _own_work(self, ticket_id: str) -> OwnWork | None:
        try:
            return own_work(self, ticket_id)
        except Exception as exc:  # noqa: BLE001 - the answer is then that of a missing ticket
            log.error("own work on a missing ticket not read: %s", type(exc).__name__)
            return None

    def _ended(self, ticket_id: str, own: OwnWork) -> str:
        try:
            count = end_open_work(self, ticket_id, own)
        except Exception as exc:  # noqa: BLE001 - nothing was sent; the next read tries again
            log.error("open work of a ticket that is gone not ended: %s", type(exc).__name__)
            return "Its open notes and prepared replies could not be ended here; try again."
        return f"{count} open notes or prepared replies were ended." if count else ""

    def _record_not_shown(self, hidden_ticket: str | None) -> None:
        """The real reason, for the administrator only. The id of a missing ticket is any text that
        the model typed, so it is left out. A failed record must not change the answer."""
        reason = "not_found" if hidden_ticket is None else "acl_scope_denied"
        log.warning("ticket not shown: %s", reason)
        self._record_access("ticket_not_shown", reason, hidden_ticket)

    def _record_access(
        self,
        action: str,
        reason: str,
        ticket_id: str | None,
        error_code: str | None = None,
        previous: str | None = None,
    ) -> None:
        """``ticket_access`` never counts as work on a ticket (``gone.own_work``)."""
        fields = {
            "action": action,
            "reasons": [reason],
            "ticket_id": ticket_id,
            "previous_ticket_id": previous,
            "tool": CURRENT_TOOL.get(),
            "error_code": error_code,
            "staff_ref": self.auth.staff_ref,
        }
        given = {name: value for name, value in fields.items() if value is not None}
        try:
            AuditTrailWriter(self.db).append(self.auth.tenant_id, "ticket_access", given)
        except Exception as exc:  # noqa: BLE001 - an error for only one of the two would tell them apart
            log.error("audit record of a refused access failed: %s", type(exc).__name__)

    async def audit_events(self, view: TicketView) -> list[CanonicalAuditEvent]:
        events = await view.once("audit", lambda: self.read(view.gateway, "list_audit_events"))
        return list(events)

    async def customer(self, view: TicketView) -> CanonicalCustomerContext | None:
        found: CanonicalCustomerContext | None = await view.once(
            "customer", lambda: self._customer(view)
        )
        return found

    async def _customer(self, view: TicketView) -> CanonicalCustomerContext | None:
        caps = await self.adapter.get_capabilities()
        if not caps.supports_customer_context:
            return None
        try:
            result: CanonicalCustomerContext | None = await view.gateway.read(
                "get_customer_context"
            )
        except CapabilityNotSupportedError:
            return None
        except (AdapterError, GatewayError) as exc:
            raise tool_error(getattr(exc, "code", "ADAPTER_ERROR"), type(exc).__name__) from None
        return result

    # ------------------------------------------------------------------ deterministic facts
    def riskier_topic(self, proposed: str | None, text: str) -> str | None:
        """Mode B: the client's model is not ours, so its topic never lowers the risk of the
        topic the configured keywords find in the customer text (equal risk: the proposal)."""
        guessed, _ = self.topic_and_stop_topics(text)
        if guessed is None or proposed is None:
            return proposed or guessed
        rules = self.settings.policy_rules()
        riskier = _RISK[topic_risk(guessed, rules)] > _RISK[topic_risk(proposed, rules)]
        return guessed if riskier else proposed

    def topic_and_stop_topics(self, text: str) -> tuple[str | None, list[str]]:
        policy = self.settings.policy
        topic = guess_topic(text, policy.topic_keywords)
        stop = detect_stop_topics(text, policy.topic_keywords, policy.stop_topics_high)
        if not text_rules_complete(text, self.settings.sla_rules()):
            stop = (*stop, TEXT_RULE_LIMIT)  # issue #58: a person decides
        return topic, sorted(set(stop))

    def stop_signals(self, view: TicketView) -> tuple[str | None, list[str]]:
        """Topic and stop topics of a ticket; a ticket that the rules do not see completely
        is one more. Custom fields and left-out mail headers can add a stop topic, but do not say
        what the topic is."""
        topic, stop = self.topic_and_stop_topics(view.client_text)
        _, in_fields = self.topic_and_stop_topics(view.fields.text)
        _, in_quotes = self.topic_and_stop_topics(view.quoted_text)
        gap = [] if view.rules_gap is None else [view.rules_gap]
        return topic, sorted({*stop, *in_fields, *in_quotes, *gap})

    async def sla(self, view: TicketView, topic: str | None) -> SlaFacts:
        """No LLM Math (FR-06-03), computed by the core's ``calculate_sla_and_rules``."""
        data = SlaInput(
            bundle=view.bundle,
            events=await self.audit_events(view),
            customer=await self.customer(view),
            topic=topic,
            text=view.client_text,
            reference_time=self.now(),
        )
        return calculate_sla_and_rules(data, self.settings.sla_rules())

    def ai_enabled(self) -> bool:
        """The T-14 rules (as ``AgentRunner``): the hot-reloaded file when configured, else the
        value loaded at start; ``SAF_AI_ENABLED`` can only switch AI off."""
        tenant = self.auth.tenant_id
        if self.kill_switch is not None:
            return self.kill_switch.is_ai_enabled(tenant)
        if env_forces_off(self.environ()):
            return False
        return self.settings.kill_switch.ai_enabled(tenant)
