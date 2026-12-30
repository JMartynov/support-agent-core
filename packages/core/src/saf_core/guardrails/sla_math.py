"""No LLM Math: waiting times, hand-off delay, hold/VIP flags and missing fields.

Everything here is computed in code from audit events, ticket flags and configuration; the model
is never asked to count minutes or compare dates.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from saf_adapter_sdk import CanonicalAuditEvent, CanonicalCustomerContext, CanonicalTicketBundle

from ..models import SlaFacts
from .grounding import LONG_CODE
from .text_rules import Scan, scan
from .unanswered import unanswered

#: Neutral detectors for common mandatory fields; configuration may add or replace them.
#: Patterns are applied case-insensitively; a part wrapped in ``(?-i:…)`` is case-sensitive
#: (error ids and codes, so ``utf-8``, ``win-10`` or ``snake_case`` words do not count).
#: They run on customer text without a time limit, so each must stay linear on hostile text
#: (``test_issue58_growth.py``): a repeat that a later start could scan again is
#: bounded, and ``++`` / ``*+`` mark repeats that never need to give characters back.
#: Not an error code: a licence, order, invoice, contract or ticket reference, known
#: by its prefix or by the word before it ("licence reference AB-1042").
_REFERENCE_PREFIX = (
    r"(?!(?:[A-Z]{1,8}-)?(?:LIC(?:EN[CS]E)?|ORD(?:ER)?|INV(?:OICE)?|PO|REF|SUB|CUST|CONTRACT|KEY|"
    r"TICKET|CASE|SN)-)"
)
_AFTER_A_REFERENCE_WORD = "".join(
    rf"(?<!(?i:{word}{end}))"
    for word in ("licen[cs]e", "order", "invoice", "contract", "reference", "ticket", "serial")
    for end in (r"\s", r":\s", r"\s(?:no|id)\s", r"\s(?:no|id):\s", r"\snumber\s", r"\snumber:\s")
)
_CODE_START = rf"\b{_AFTER_A_REFERENCE_WORD}{_REFERENCE_PREFIX}"
DEFAULT_FIELD_PATTERNS: Mapping[str, str] = {
    "os": r"\b(?:windows(?:\s*\d+)?|linux|ubuntu|debian|macos|mac os|os x|red ?hat)\b",
    "ram": r"\b\d+\s*(?:gb|gib|mb)\s*(?:of\s+)?ram\b|\bram\b[^.\n]{0,12}\d+\s*(?:gb|gib)",
    "client_version": r"\b(?:version|client|v)\s*+[\w.-]{0,64}?\d\.\d[\w.-]*+",
    "error_id": rf"(?-i:{LONG_CODE}|{_CODE_START}[A-Z][A-Z0-9]++(?:-[A-Z0-9]++){{0,8}}-\d+\b)",
    "error_code": (
        rf"(?-i:{LONG_CODE}|{_CODE_START}[A-Z][A-Z0-9_]++(?:-[A-Z0-9]++){{0,8}}-\d+\b"
        r"|\b[A-Z]{2,}_[A-Z_]{2,}\b)"
    ),
}
DEFAULT_WAIT_MARKERS: tuple[str, ...] = (
    r"\bvacation\b",
    r"\bholiday\b",
    r"\bout of (?:the )?office\b",
    r"\bwill (?:check|test|try|look|get back)\b[^.\n]{0,60}\b(?:next|after|on|when)\b",
    r"\bback on\b",
)
#: Searched in-process; every other pattern (tenant configuration) runs under the time limit.
CORE_PATTERNS = frozenset({*DEFAULT_FIELD_PATTERNS.values(), *DEFAULT_WAIT_MARKERS})


WAITING_UNKNOWN = (
    "Waiting time unknown: the status history does not say who had to act. This does not mean that "
    "nobody waited or that the ticket is in time; check by hand."
)


@dataclass(frozen=True)
class SlaRules:
    waiting_client_statuses: frozenset[str] = frozenset(
        {"waiting_on_customer", "waiting_on_client", "pending_customer"}
    )
    waiting_staff_statuses: frozenset[str] = frozenset(
        {"waiting_on_l2", "waiting_on_staff", "escalated"}
    )
    #: Nobody waits here. "open", "new" or "pending" do not say who has to act, so
    #: they are no defaults: time in a status that no list names makes the waiting time unknown.
    not_waiting_statuses: frozenset[str] = frozenset({"closed", "resolved", "archived"})
    wait_markers: tuple[str, ...] = DEFAULT_WAIT_MARKERS
    field_patterns: Mapping[str, str] = field(default_factory=lambda: dict(DEFAULT_FIELD_PATTERNS))
    mandatory_fields: Mapping[str, Sequence[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class SlaInput:
    bundle: CanonicalTicketBundle
    events: Sequence[CanonicalAuditEvent]
    customer: CanonicalCustomerContext | None
    topic: str | None
    text: str  # normalized, PII-stripped customer text
    reference_time: datetime
    #: Label and value of the form fields that the customer filled in, masked.
    form: Sequence[tuple[str, str]] = ()


def _minutes(start: datetime, end: datetime) -> int:
    return max(0, int((end - start).total_seconds() // 60))


def _statuses(changes: Sequence[CanonicalAuditEvent], now: str) -> list[str | None]:
    """The status before the first change and after each one. ``None``: not known, because the next
    change or the current status ``now`` shows that a change in between is missing."""
    after = [change.new_value or None for change in changes]
    #: what the next change says about the same time; without an old value nothing contradicts
    seen_later = [*(change.old_value or None for change in changes[1:]), now]
    pairs = zip(after, seen_later, strict=True)
    kept = [None if later is not None and later != status else status for status, later in pairs]
    return [changes[0].old_value or None, *kept]


def _changes(data: SlaInput) -> list[CanonicalAuditEvent]:
    changes = (e for e in data.events if e.event_type == "status_change")
    return sorted(changes, key=lambda e: e.occurred_at)


def status_seconds(data: SlaInput) -> list[tuple[str | None, float]]:
    """Each status since the creation with its duration; ``None`` where the history does not say
    which one it was. Empty without any status change."""
    changes = _changes(data)
    if not changes:
        return []
    times = [data.bundle.created_at, *(e.occurred_at for e in changes), data.reference_time]
    spans = zip(_statuses(changes, data.bundle.status_ref), times, times[1:], strict=False)
    return [(status, max(0.0, (end - start).total_seconds())) for status, start, end in spans]


def waiting_minutes(data: SlaInput, statuses: frozenset[str], rules: SlaRules) -> int | None:
    """Minutes in ``statuses``. ``None``: not known, because there is no status
    history or the ticket spent a minute or more, all stays together, in a status that is not known
    or that no list of the rules names."""
    spent = status_seconds(data)
    known = rules.waiting_client_statuses | rules.waiting_staff_statuses
    known |= rules.not_waiting_statuses
    unnamed = sum(seconds for status, seconds in spent if status not in known)
    if unnamed >= 60 or not spent:
        return None
    return int(sum(seconds for status, seconds in spent if status in statuses) // 60)


def waited_at_least(data: SlaInput, statuses: frozenset[str]) -> int | None:
    """The certain part of a waiting time whose total is not known. A stay counts only
    if the next change names the same old status; the last one, if every change after the first
    names one (the first may be the creation).
    ``None``: not one certain minute, or the history has no old values, so a gap would not show."""
    changes = _changes(data)
    confirmed = [bool(change.old_value) for change in changes]
    last = any(confirmed) and all(confirmed[1:])
    stays = zip(status_seconds(data), [*confirmed, last], strict=False)
    seconds = sum(spent for (status, spent), sure in stays if sure and status in statuses)
    return int(seconds // 60) or None


def _waiting(data: SlaInput, rules: SlaRules) -> dict[str, int | None]:
    facts: dict[str, int | None] = {}
    lists = {"client": rules.waiting_client_statuses, "staff": rules.waiting_staff_statuses}
    for who, statuses in lists.items():
        total = waiting_minutes(data, statuses, rules)
        facts[f"waiting_{who}_min"] = total
        if total is None:
            facts[f"waiting_{who}_at_least_min"] = waited_at_least(data, statuses)
    return facts


def waiting_values(sla: SlaFacts) -> dict[str, int | str]:
    """The waiting minutes for a reader, with the word "unknown" where they are not known."""
    pairs = {
        "waiting_client_min": sla.waiting_client_min,
        "waiting_staff_min": sla.waiting_staff_min,
    }
    return {name: "unknown" if value is None else value for name, value in pairs.items()}


def sla_note_lines(sla: SlaFacts) -> list[str]:
    """The SLA part of an internal note."""
    waiting = waiting_values(sla)
    parts = {
        "waiting_client_min": sla.waiting_client_at_least_min,
        "waiting_staff_min": sla.waiting_staff_at_least_min,
    }
    shown = {
        name: f"{value} (at least {parts[name]})" if value == "unknown" and parts[name] else value
        for name, value in waiting.items()
    }
    values = {**shown, "handoff_delay_min": sla.handoff_delay_min}
    lines = ["SLA: " + ", ".join(f"{name}={value}" for name, value in values.items())]
    if "unknown" in waiting.values():
        lines.append(WAITING_UNKNOWN)
    if sla.unanswered_since is not None:
        since = sla.unanswered_since.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
        # Also true for a closed ticket whose last message is only a "thank you".
        minutes = sla.unanswered_min
        lines.append(
            f"Customer message without a public reply at least since {since} ({minutes} min)."
        )
    return lines


def is_escalation(event: CanonicalAuditEvent) -> bool:
    """A transfer away from an existing group (not the initial assignment)."""
    return event.event_type == "group_transfer" and event.old_value is not None


def handoff_delay_minutes(events: Sequence[CanonicalAuditEvent], ref: datetime) -> int | None:
    """Minutes from the last escalation to the next action by someone else (or to ``ref``)."""
    ordered = sorted(events, key=lambda e: e.occurred_at)
    transfers = [i for i, e in enumerate(ordered) if is_escalation(e)]
    if not transfers:
        return None
    start = ordered[transfers[-1]]
    for later in ordered[transfers[-1] + 1 :]:
        if later.actor_ref != start.actor_ref and not later.is_agent_action:
            return _minutes(start.occurred_at, later.occurred_at)
    return _minutes(start.occurred_at, ref)


def _scan(text: str, patterns: Sequence[str]) -> Scan:
    return scan(text, patterns, trusted=CORE_PATTERNS)


def text_rules_complete(text: str, rules: SlaRules) -> bool:
    """False when the text could not be checked against every wait marker and field pattern in
    time. ``missing_fields`` then lists the unanswered fields; a person decides."""
    return _scan(text, (*rules.wait_markers, *rules.field_patterns.values())).complete


def extract_facts(text: str, rules: SlaRules) -> list[str]:
    """``"os: Windows 10"`` for every field the text mentions."""
    matches = _scan(text, tuple(rules.field_patterns.values())).matches
    return [
        f"{name}: {match.strip()}"
        for name, match in zip(rules.field_patterns, matches, strict=True)
        if match is not None
    ]


def client_requested_wait(text: str, markers: Sequence[str]) -> bool:
    return any(match is not None for match in _scan(text, markers).matches)


#: What a form holds when nobody has answered, without the signs around it.
_NOT_GIVEN = frozenset(
    (
        "",
        "n/a",
        "na",
        "none selected",
        "tbd",
        "unknown",
        "unbekannt",
        "select",
        "please select",
        "please choose",
        "bitte wählen",
        "bitte auswählen",
    )
)
_AROUND = " \t\r\n.-\u2013\u2014\u2026?*<>[]()"


def _is_given(value: str) -> bool:
    return value.strip(_AROUND).lower() not in _NOT_GIVEN


def missing_fields(
    text: str, topic: str | None, rules: SlaRules, form: Sequence[tuple[str, str]] = ()
) -> list[str]:
    """Mandatory fields of the topic that neither the text nor the form mentions: one consolidated
    list."""
    given = [(label, value) for label, value in form if _is_given(value)]
    text = "\n".join([text, *(f"{label}: {value}" for label, value in given)])
    required = rules.mandatory_fields.get(topic or "", ())
    known = {name: rules.field_patterns[name] for name in required if name in rules.field_patterns}
    matches = _scan(text, tuple(known.values())).matches
    found = {name for name, match in zip(known, matches, strict=True) if match is not None}
    found |= {name for name in required if any(_is_label(label, name) for label, _ in given)}
    found |= stated_as_none(text, [name for name in required if name not in found])
    return [name for name in required if name not in found]


#: "There is no error message", "without any error", "we do not see an error message".
_NONE = re.compile(
    r"(?:\b(?:no|without(?:\s(?:any|an?))?)|(?:\bnot|n't)\s(?:\w{1,20}+\s)?(?:any|an?))\s"
    r"(?=((?:[\w-]{1,30}+\s?){1,4}+))",
    re.I,
)


def stated_as_none(text: str, names: Sequence[str]) -> set[str]:
    """The fields the customer says do not exist: that is an answer, so nobody asks
    again. The words are those of the field name; "no error" answers every ``error_…`` field."""
    said = [match.group(1).lower() for match in _NONE.finditer(" ".join(text.split()))]
    return {name for name in names if any(_names(words, name) for words in said)}


def _names(words: str, name: str) -> bool:
    spoken = words.replace("-", " ").split()
    parts = name.lower().split("_")
    if _same_words(spoken[: len(parts)], parts):
        return True
    return parts[0] == "error" and _same_words(spoken[:1], ["error"])


def _is_label(label: str, name: str) -> bool:
    words = re.findall(r"\w+", label.lower().replace("_", " "))
    return _same_words(words, name.lower().split("_"))


def _same_words(spoken: list[str], parts: list[str]) -> bool:
    return [word.rstrip("s") for word in spoken] == [part.rstrip("s") for part in parts]


def _vip_flags(data: SlaInput) -> tuple[bool, bool]:
    ctx = data.customer
    vip = data.bundle.is_vip or bool(ctx and ctx.is_vip)
    if ctx is None:
        return vip, False
    renewal = bool(ctx.open_sales_refs) and ctx.renewal_risk in ("medium", "high")
    flagged = ctx.facts.get("sales_follow_up_candidate", "").lower() == "true"
    return vip, flagged or (vip and (renewal or bool(ctx.open_sales_refs)))


def calculate_sla_and_rules(data: SlaInput, rules: SlaRules) -> SlaFacts:
    ref = data.reference_time
    vip, discovery = _vip_flags(data)
    state, since = unanswered(data.bundle, ref)
    return SlaFacts(
        **_waiting(data, rules),
        last_customer_message=state,
        unanswered_since=since,
        unanswered_min=None if since is None else _minutes(since, ref),
        handoff_delay_min=handoff_delay_minutes(data.events, ref),
        client_requested_wait=client_requested_wait(data.text, rules.wait_markers),
        is_vip=vip,
        sales_follow_up_candidate=discovery,
        is_legal_or_billing_hold=data.bundle.is_legal_or_billing_hold,
        missing_fields=missing_fields(data.text, data.topic, rules, data.form),
    )
