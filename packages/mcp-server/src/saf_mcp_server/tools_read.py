"""What the read tools return (read side); ``tools_ticket`` puts the parts together.

Each part is an allowlist DTO capped at ~2,000 estimated tokens, with PII masked and untrusted
text inside XML boundaries. Every adapter read goes through the core's ``ToolGateway``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, TypeVar

from pydantic import Field
from saf_adapter_sdk import (
    MAX_OUTPUT_TOKENS,
    CanonicalAuditEvent,
    CanonicalTicketBundle,
    CanonicalTimelineEntry,
    estimate_tokens,
)
from saf_core.dedup.engine import SUBJECT
from saf_core.form_fields import typed_text
from saf_core.fsm.flags import customer_flags
from saf_core.fsm.note import SEARCH_FAILED, searched_line
from saf_core.gateway.errors import ArticleSearchFailedError
from saf_core.guardrails.cut_text import PLAIN, read_body, read_subject
from saf_core.guardrails.pii_strip import mask
from saf_core.guardrails.prompt_boundary import (
    UNTRUSTED_EMAIL_TAG,
    UNTRUSTED_KNOWLEDGE_TAG,
    wrap_untrusted,
)
from saf_core.guardrails.rule_text import is_source_incomplete
from saf_core.models import KnowledgeHit
from saf_core.ticket_rules import is_own_note

from .models import (
    AllowedValues,
    AttachmentInfo,
    AuditItem,
    EpisodicContext,
    HistoryPage,
    InvestigationBundle,
    KnowledgeResult,
    KnowledgeSearch,
    MergedTicket,
    Out,
    SlaReport,
    TimelineItem,
)
from .names import Names
from .service import (
    UNTRUSTED_ATTACHMENT_TAG,
    UNTRUSTED_AUDIT_TAG,
    McpBackend,
    TicketView,
    _messages,
    capped_text,
    clean_text,
    entry_text,
    masked_text,
    tool_error,
)
from .staff_activity import staff_activity
from .tools_reply import characters_to_avoid, reply_stops

TicketId = Annotated[
    str,
    Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9_.:-]+$",
        description="The ticket's id, as find_tickets returns it.",
    ),
]
M = TypeVar("M", bound=Out)
COMPACT_ENTRIES = 8  # the spec's "last 5-10 events"
PAGE_SIZE = 10
AUDIT_ON_FIRST_PAGE = 20
_TOKEN_MARGIN = 16  # room for the estimated_tokens field itself
MERGED_SHOWN = 10
NAME_LIMIT = 120  # attachment names, knowledge titles
_ENOUGH = 5000  # characters of a message; the longest text that is shown has 1,200
EntryText = tuple[str, tuple[str, ...]]  # the masked text, and the kinds of masked values
TextReader = Callable[[CanonicalTicketBundle, CanonicalTimelineEntry, int], EntryText]


@dataclass(frozen=True)
class Stage:
    """One step of shrinking a result: text length per item and how many side items to keep."""

    chars: int
    side_items: int

    def cut(self, text: str, limit: int | None = None) -> str:
        return cut(text, min(self.chars, limit) if limit else self.chars)


#: Tried in order until the result fits; the last stage keeps no side items at all.
STAGES = (Stage(1200, 50), Stage(600, 20), Stage(300, 10), Stage(120, 5), Stage(60, 0))
#: In the first view of a ticket, entries are left out before their texts get shorter than this.
READABLE = 300


def cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + " [cut]"


def tokens(model: Out) -> int:
    """Estimate of what the client receives: JSON with every letter as it is. The
    rule of ``trim_bundle``; its spaces are not sent, so it is a little too high."""
    return json_tokens(model.model_dump(mode="json"))


def json_tokens(value: object) -> int:
    return estimate_tokens(json.dumps(value, ensure_ascii=False))


def evidence_of(model: InvestigationBundle | HistoryPage) -> dict[str, object]:
    """What a read result adds to the session's grounding evidence: everything except notes the
    server itself wrote (they repeat earlier proposals, not facts) and its hint about colleagues."""
    dump = model.model_dump(mode="json", exclude={"staff_activity"})
    dump["entries"] = [
        e for e in dump["entries"] if not is_own_note(e["text"], e["is_agent_action"])
    ]
    return dump


def checked(model: M) -> M:
    """Every result of a tool, and every part of ``read_ticket``, stays under the
    ~2,000-token cap, or it fails."""
    if tokens(model) > MAX_OUTPUT_TOKENS:
        raise tool_error("RESULT_TOO_LARGE")
    return model


def _chronological(entries: Sequence[CanonicalTimelineEntry]) -> list[CanonicalTimelineEntry]:
    return sorted(entries, key=lambda e: (e.created_at, e.entry_id))


def timeline(
    bundle: CanonicalTicketBundle,
    entries: Sequence[CanonicalTimelineEntry],
    limit: int,
    read: TextReader = entry_text,
) -> tuple[list[TimelineItem], set[str]]:
    items: list[TimelineItem] = []
    kinds: set[str] = set()
    for e in entries:
        text, found = read(bundle, e, limit)
        kinds.update(found)
        items.append(
            TimelineItem(
                entry_id=e.entry_id,
                kind=e.kind,
                channel=e.channel,
                created_at=e.created_at,
                is_agent_action=e.is_agent_action,
                text=text,
                attachment_ids=list(e.attachment_ids),
            )
        )
    return items, kinds


def _newest(entries: Iterable[CanonicalTimelineEntry]) -> CanonicalTimelineEntry | None:
    return max(entries, key=lambda e: (e.created_at, e.entry_id), default=None)


def newest_from_customer(
    entries: Sequence[CanonicalTimelineEntry],
) -> CanonicalTimelineEntry | None:
    """An automatic mail, such as an absence note, only if the customer wrote nothing else."""
    found = [e for e in entries if e.kind == "client"]
    return _newest(e for e in found if not e.is_auto_reply) or _newest(found)


def _protected(entries: Sequence[CanonicalTimelineEntry]) -> list[CanonicalTimelineEntry]:
    """The newest message of the customer, and the newest reply of the staff if it came later:
    without it an answered question looks unanswered."""
    customer = newest_from_customer(entries)
    if customer is None:
        return []
    since = (customer.created_at, customer.entry_id)
    later = [e for e in entries if e.kind == "staff" and (e.created_at, e.entry_id) > since]
    reply = _newest(e for e in later if not e.is_auto_reply)
    return [customer] if reply is None else [customer, reply]


def without_oldest(
    entries: Sequence[CanonicalTimelineEntry], drop: int
) -> list[CanonicalTimelineEntry]:
    """Leaves out the oldest entries first, then the protected ones, the customer's last."""
    protected = _protected(entries)
    ids = {id(e) for e in protected}
    order = [e for e in entries if id(e) not in ids] + protected[::-1]
    kept = {id(e) for e in order[drop:]}
    return [e for e in entries if id(e) in kept]


def _first_that_fits(build: Callable[[int, Stage], M], tries: Iterable[tuple[int, Stage]]) -> M:
    """Fails rather than return an oversized result."""
    cap = MAX_OUTPUT_TOKENS - _TOKEN_MARGIN
    for drop, stage in tries:
        candidate = build(drop, stage)
        if tokens(candidate) <= cap:
            return candidate
    raise tool_error("RESULT_TOO_LARGE")


def _dropping(stages: Sequence[Stage], count: int, least: int = 1) -> list[tuple[int, Stage]]:
    """Per stage (shorter texts, fewer side items) drop items one by one, but keep ``least``: a
    shortened item says more than none. Without any item only if nothing else fits."""
    tries = [(drop, stage) for stage in stages for drop in range(max(count - least, 0) + 1)]
    return [*tries, (count, STAGES[-1])]


def _fit(build: Callable[[int, Stage], M], count: int) -> M:
    return _first_that_fits(build, _dropping(STAGES, count))


def _fit_readable(build: Callable[[int, Stage], M], count: int, least: int) -> M:
    """Shorten texts first, but drop items before a text gets shorter than ``READABLE``."""
    readable = [stage for stage in STAGES if stage.chars >= READABLE]
    last_stages = STAGES[len(readable) - 1 :]
    all_items = [(0, stage) for stage in readable]
    return _first_that_fits(build, [*all_items, *_dropping(last_stages, count, least)])


def fit_text_first(build: Callable[[int, Stage], M], count: int) -> M:
    """For paged results: shorten texts through every stage before dropping any item; items
    dropped at the last stage are counted by the caller (``entries_omitted``)."""
    all_items = [(0, stage) for stage in STAGES]
    return _first_that_fits(build, [*all_items, *_dropping(STAGES[-1:], count)])


# ------------------------------------------------------------------ 1. investigation bundle


def _attachments(bundle: CanonicalTicketBundle, stage: Stage) -> list[AttachmentInfo]:
    return [
        AttachmentInfo(
            file_id=a.attachment_id,
            filename=wrap_untrusted(
                stage.cut(typed_text(a.filename), NAME_LIMIT), UNTRUSTED_ATTACHMENT_TAG
            ),
            mime=a.mime,
            size_bytes=a.size_bytes,
        )
        for a in bundle.attachments[: stage.side_items]
    ]


def _compact(bundle: CanonicalTicketBundle) -> list[CanonicalTimelineEntry]:
    """The last entries of the whole ticket, always with the protected ones. The adapter's own cut
    leaves out entries before any text is shortened, and may leave out the customer's message when
    a long reply of the staff came after it."""
    entries = _chronological((bundle.untrimmed or bundle).entries)
    kept = without_oldest(entries, max(len(entries) - COMPACT_ENTRIES, 0))
    as_cut = {e.entry_id: e for e in bundle.entries}
    return [as_cut.get(e.entry_id) or _shortened(e) for e in kept]


def _shortened(entry: CanonicalTimelineEntry) -> CanonicalTimelineEntry:
    """Only for an entry that the adapter left out: ``read_body`` finds its whole text and masks the
    beginning of it."""
    return entry.model_copy(update={"body": entry.body[:_ENOUGH]})


@dataclass
class _ViewTexts:
    """Masks each text once, however often the view is tried: masking is slow. The newest message
    of the customer may have twice as much text as the other entries."""

    newest: CanonicalTimelineEntry | None
    masked: dict[int, EntryText] = field(default_factory=dict)

    def __call__(
        self, bundle: CanonicalTicketBundle, entry: CanonicalTimelineEntry, limit: int
    ) -> EntryText:
        room = min(2 * limit, STAGES[0].chars) if entry is self.newest else limit
        if id(entry) not in self.masked:
            self.masked[id(entry)] = masked_text(bundle, entry)
        text, kinds = self.masked[id(entry)]
        return capped_text(entry, text, room), kinds


def _from_customer(entries: Sequence[CanonicalTimelineEntry]) -> int:
    return sum(e.kind == "client" for e in entries)


def _form_text(view: TicketView, stage: Stage) -> str | None:
    lines = [f"{stage.cut(label, NAME_LIMIT)}: {stage.cut(v)}" for label, v in view.form_fields]
    return wrap_untrusted("\n".join(lines), UNTRUSTED_EMAIL_TAG) if lines else None


NOT_READ = "Part of this ticket could not be read here."
READ_IT_YOURSELF = "Tell the engineer first, and to open the ticket in the helpdesk for it."


def _not_read(bundle: CanonicalTicketBundle) -> str | None:
    whole = bundle.untrimmed or bundle
    if not is_source_incomplete(bundle):
        return None
    return f"{bundle.unread_note or whole.unread_note or NOT_READ} {READ_IT_YOURSELF}"


def _merged(backend: McpBackend, bundle: CanonicalTicketBundle) -> dict[str, Any]:
    """The adapter names the ticket that this one was merged into first. With a list of test
    tickets only these are named, and it stays open whether there are others."""
    whole = bundle.untrimmed or bundle
    in_test = backend.test_ticket_allowlist is not None
    found = [
        MergedTicket(ticket_id=r.ticket_id, number=r.number, relation=r.relation)
        for r in whole.related
        if r.relation != "linked" and backend.in_test_list(r.ticket_id)
    ]
    is_known = bool(found) or (whole.is_merge_known and not in_test)
    # What the adapter left out may be merged or only linked: nobody knows how many are missing.
    is_open = whole.related_omitted or in_test
    omitted = "unknown" if is_open else len(found[MERGED_SHOWN:])
    return {
        "merged_tickets": found[:MERGED_SHOWN] if is_known else "unknown",
        "merged_tickets_omitted": omitted,
    }


def _bundle_model(
    view: TicketView, entries: list[CanonicalTimelineEntry], stage: Stage, read: TextReader
) -> InvestigationBundle:
    b = view.bundle
    items, kinds = timeline(b, entries, stage.chars, read)
    subject = stage.cut(SUBJECT.mask(read_subject(b, SUBJECT)), 300)
    attachments = _attachments(b, stage)
    return InvestigationBundle(
        ticket_id=b.ticket_id,
        number=b.number,
        not_read=_not_read(b),
        subject=wrap_untrusted(subject, UNTRUSTED_EMAIL_TAG),
        form_fields=_form_text(view, stage),
        has_other_fields=view.has_other_fields,
        status_ref=b.status_ref,
        priority_ref=b.priority_ref,
        group_ref=b.group_ref,
        category_ref=b.category_ref,
        state=b.state,
        sla_ref=b.sla_ref,
        due_at=b.due_at,
        is_overdue=b.is_overdue,
        is_vip=b.is_vip,
        is_legal_or_billing_hold=b.is_legal_or_billing_hold,
        reply_recipients="unknown" if b.reply_recipients is None else b.reply_recipients,
        created_at=b.created_at,
        updated_at=b.updated_at,
        version_token=b.version_token,
        correlation_id=view.correlation_id,
        entries=items,
        automatic_entry_ids=[e.entry_id for e in entries if e.is_auto_reply],
        older_entries_omitted=b.older_entries_omitted + len(b.entries) - len(entries),
        customer_messages_omitted=_from_customer((b.untrimmed or b).entries)
        - _from_customer(entries),
        attachments=attachments,
        attachments_omitted=len(b.attachments) - len(attachments),
        redaction_kinds=sorted(kinds | set(view.redactions)),
        prompt_injection_suspected=view.prompt_injection,
        estimated_tokens=0,
    )


def _ids(view: TicketView) -> list[tuple[str, str | None]]:
    b = view.bundle
    return [
        ("status_ref", b.status_ref),
        ("priority_ref", b.priority_ref),
        ("group_ref", b.group_ref),
        ("category_ref", b.category_ref),
    ]


async def allowed_values(backend: McpBackend, view: TicketView) -> AllowedValues:
    names = await backend.names()
    if names is None:
        raise tool_error("NAMES_UNAVAILABLE", "the helpdesk does not tell them now; use the ids")
    found = {
        "groups": names.allowed("group_ref"),
        "statuses": names.allowed("status_ref", view.bundle.group_ref),
        "priorities": names.allowed("priority_ref"),
        "categories": names.allowed("category_ref"),
    }

    def build(most: int) -> AllowedValues:
        kept = {name: dict(list(values.items())[:most]) for name, values in found.items()}
        omitted = sum(len(found[name]) - len(kept[name]) for name in found)
        return AllowedValues(**kept, values_omitted=omitted)

    tries = (build(most) for most in (100, 50, 25, 10))
    result = next((r for r in tries if tokens(r) <= MAX_OUTPUT_TOKENS), build(5))
    shown = [f"{ref} {name}" for values in found.values() for ref, name in values.items()]
    backend.evidence.add_strings(view.bundle.ticket_id, shown)
    return checked(result)


async def investigation_bundle(backend: McpBackend, view: TicketView) -> InvestigationBundle:
    ticket_id = view.bundle.ticket_id
    kept = _compact(view.bundle)
    read = _ViewTexts(newest_from_customer(kept))
    names = await backend.names() or Names()
    same_for_all = {
        "reply_characters_to_avoid": await characters_to_avoid(backend),
        **{name.replace("_ref", "_name"): names.name(name, ref) for name, ref in _ids(view)},
        "staff_activity": staff_activity(backend, view.bundle),
        **_merged(backend, view.bundle),
    }

    def build(drop: int, stage: Stage) -> InvestigationBundle:
        made = _bundle_model(view, without_oldest(kept, drop), stage, read)
        return made.model_copy(update=same_for_all)

    result = _fit_readable(build, len(kept), len(_protected(kept)))
    result = result.model_copy(update={"estimated_tokens": tokens(result)})
    backend.evidence.add_strings(ticket_id, evidence_of(result))
    return checked(result)


# ------------------------------------------------------------------ 2. full history


def _audit_text(value: str, limit: int) -> str:
    return wrap_untrusted(cut(clean_text(value), limit), UNTRUSTED_AUDIT_TAG)


def _audit_value(value: str | None, stage: Stage) -> str | None:
    return None if value is None else _audit_text(value, stage.chars // 4)


def audit_items(events: Sequence[CanonicalAuditEvent], stage: Stage) -> list[AuditItem]:
    keep = min(AUDIT_ON_FIRST_PAGE, stage.side_items)
    ordered = sorted(events, key=lambda e: e.occurred_at)
    newest = ordered[max(0, len(ordered) - keep) :] if keep else []
    return [
        AuditItem(
            event_type=e.event_type,
            field=_audit_text(e.field, 64),
            old_value=_audit_value(e.old_value, stage),
            new_value=_audit_value(e.new_value, stage),
            occurred_at=e.occurred_at,
            is_agent_action=e.is_agent_action,
        )
        for e in newest
    ]


async def full_history(backend: McpBackend, view: TicketView, page: int) -> HistoryPage:
    ticket_id = view.bundle.ticket_id
    newest_first = list(reversed(_chronological(view.bundle.entries)))
    total = len(newest_first)
    pages = math.ceil(total / PAGE_SIZE)
    chunk = _chronological(newest_first[(page - 1) * PAGE_SIZE : page * PAGE_SIZE])
    events = await backend.audit_events(view) if page == 1 else []

    def build(drop: int, stage: Stage) -> HistoryPage:
        items, _ = timeline(view.bundle, without_oldest(chunk, drop), stage.chars)
        audit = audit_items(events, stage)
        return HistoryPage(
            ticket_id=ticket_id,
            page=page,
            page_size=PAGE_SIZE,
            total_pages=pages,
            total_entries_available=total,
            adapter_omitted=view.bundle.older_entries_omitted,
            has_more=page < pages,
            entries=items,
            entries_omitted=drop,
            audit_events=audit,
            audit_events_omitted=len(events) - len(audit),
        )

    result = fit_text_first(build, len(chunk))
    backend.evidence.add_strings(ticket_id, evidence_of(result))
    return checked(result)


# ------------------------------------------------------------------ 3. knowledge


def _knowledge_result(hit: KnowledgeHit, stage: Stage) -> KnowledgeResult:
    return KnowledgeResult(
        kb_id=hit.kb_id,
        title=wrap_untrusted(stage.cut(clean_text(hit.title), NAME_LIMIT), UNTRUSTED_KNOWLEDGE_TAG),
        source_type=hit.source_type,
        visibility=hit.visibility,
        text=wrap_untrusted(stage.cut(clean_text(hit.body)), UNTRUSTED_KNOWLEDGE_TAG),
    )


async def search_knowledge(
    backend: McpBackend, query: str, visibility: Literal["public", "internal"], top_k: int
) -> KnowledgeSearch:
    """Tenant, ACL scopes, ``status='active'`` and validity dates come from the AuthContext and
    the SQL pre-filter of the core's knowledge engine, never from arguments."""
    await backend.ensure_knowledge()
    effective = backend.narrow_visibility(visibility)
    gateway = await backend.gateway("", effective, top_k)
    try:
        hits: list[KnowledgeHit] = await backend.answered(
            lambda: gateway.read("search_verified_knowledge", {"query": query})
        )
        readable = gateway.readable_articles()
    except ArticleSearchFailedError as exc:
        raise tool_error(exc.code, SEARCH_FAILED) from None
    note = None if hits else f"Nothing found. {searched_line(readable)}"

    def build(drop: int, stage: Stage) -> KnowledgeSearch:
        kept = hits[: len(hits) - drop]
        results = [_knowledge_result(h, stage) for h in kept]
        return KnowledgeSearch(
            visibility=effective,
            top_k=top_k,
            results=results,
            articles_readable=readable,
            note=note,
            results_omitted=drop,
        )

    result = checked(_fit(build, len(hits)))
    shown = hits[: len(result.results)]
    backend.identity.show(shown)
    for hit in shown:  # the whole article, also where its text was shortened
        backend.evidence.knowledge.append(clean_text(f"{hit.kb_id}: {hit.title}. {hit.body}"))
    return result


# ------------------------------------------------------------------ 4. episodic context


async def episodic_context(backend: McpBackend, view: TicketView) -> EpisodicContext:
    """Live helpdesk data first; without a customer graph, the ticket's own history."""
    bundle = view.bundle
    ticket_id = bundle.ticket_id
    customer = await backend.customer(view)
    messages = _messages(bundle)
    client = [e for e in messages if e.kind == "client"]
    first = mask(read_body(bundle, client[0], PLAIN)) if client else ""
    backend.dedup.record(backend.auth.tenant_id, bundle, first)
    dedup = backend.dedup.evaluate(
        backend.auth.tenant_id, ticket_id, backend.auth.acl_scopes, backend.test_ticket_allowlist
    )
    is_vip = bundle.is_vip or bool(customer and customer.is_vip)
    return EpisodicContext(
        ticket_id=ticket_id,
        source="customer_context" if customer is not None else "ticket_history",
        is_vip=is_vip,
        organization_known=bool(customer and customer.organization_ref)
        or bool(bundle.organization_ref),
        open_sales_count=len(customer.open_sales_refs) if customer else 0,
        renewal_risk=customer.renewal_risk if customer else None,
        flags=(["vip"] if is_vip else []) + customer_flags(customer),
        probable_duplicate_of=dedup.probable_duplicate_of,
        cluster_id=dedup.cluster_id,
        client_messages=len(client),
        staff_messages=len(messages) - len(client),
        first_contact_at=client[0].created_at if client else None,
        last_contact_at=client[-1].created_at if client else None,
    )


# ------------------------------------------------------------------ 5. SLA and rules


async def sla_and_rules(backend: McpBackend, view: TicketView) -> SlaReport:
    topic, stop_topics = backend.stop_signals(view)
    facts = await backend.sla(view, topic)
    return SlaReport(
        ticket_id=view.bundle.ticket_id,
        reference_time=backend.now(),
        topic=topic,
        stop_topics=stop_topics,
        reply_stops=await reply_stops(backend, view),
        **facts.model_dump(),
    )
