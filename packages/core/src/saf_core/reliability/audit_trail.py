"""Append-only ``audit_trail_decisions`` with a SHA-256 hash chain and a Zero-PII guard
(ADR-010).

Every entry links to the tenant's previous one (``prev_hash``; the storage layer's genesis marker
for the first) and ``entry_hash = sha256(canonical fields + prev_hash)``; the chain itself is
built by ``saf_storage_sqlite.append_decision`` inside one ``BEGIN IMMEDIATE`` transaction, and
``UNIQUE (tenant_id, prev_hash)`` rejects a fork. With a ``WriterQueue`` the appends of a process
are additionally serialised on one writer thread.

Before anything is written the record is checked: only allowlisted field names, and no value
(nested ones included) may look like an e-mail address, phone number, access token, API key,
private key, card number or a URI with credentials or a database connection string. Violations
raise ``AuditZeroPIIViolationError`` and nothing is written; the error never quotes the value.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from saf_storage_sqlite import (
    Database,
    PersonalDataInAuditError,
    WriterQueue,
    append_decision,
    first_chain_break,
    verify_hash_chain,
)

from ..guardrails.email_address import EMAIL

#: Field names an audit record may carry: IDs, labels, counts, verdicts and hashes only.
AUDIT_FIELDS = frozenset(
    {
        # Decision provenance
        "input_snapshot_hash",
        "subject_ref",
        "prompt_version",
        "model_id",
        "tool_trace_ref",
        "grounding_verdict",
        "policy_verdict",
        "approved_by",
        "case_id",  # a ticket that needed a person, and who took or closed the case
        "case_reason",
        "taken_by",
        "decision_seconds",  # from display to decision, only with an approval by a person
        # Mode A run summary
        "ticket_id",
        "previous_ticket_id",  # the ticket chat moved on from it
        "correlation_id",
        "outcome",
        "action",
        "risk_level",
        "reasons",
        "topic",
        "flags",
        "kb_ids",
        # Articles found and articles the search could read; None: no search
        "kb_found",
        "kb_readable",
        "kb_search_failed",  # nobody knows whether there is an article
        "fields_left_out",  # names of filled form fields that the model did not get
        "redaction_kinds",
        "ungrounded_entity_hashes",
        "text_hash",  # replies: the approved text; automatic runs wrote it until 2026-12-27
        "llm_calls",
        "degraded_mode",
        "error_code",
        # See saf_core.identity: program, rules, prompt and model; articles and model calls
        "config_identity",
        "run_details",
        # MCP Mode B write tools
        "tool",
        "mode",
        "status",
        "content_hash",
        "note_id",
        "already_existed",
        "staff_ref",
        # Customer attachments
        "attachment_id",
        "internal_source",
        # Ticket search: how many tickets were shown; never the search text
        "result_count",
        # Execution ledger
        "idempotency_key",
        "step_index",
        "ledger_status",
        "completed_steps",
        "failed_steps",
        "human_review_reason",
        "external_result_ref",
    }
)
#: Opaque identifiers: helpdesk ids may be long numbers, so the free-text checks that look at
#: digits only (card numbers, phone numbers without "+") are not applied to them; the e-mail,
#: token, key and URI checks still are.
ID_FIELDS = frozenset(
    {
        "ticket_id",
        "previous_ticket_id",
        "note_id",
        "kb_ids",
        "correlation_id",
        "idempotency_key",
        "external_result_ref",
        "staff_ref",
        "attachment_id",
        "run_id",
        # article ids are inside; the names from outside are checked in ``saf_core.identity``
        "config_identity",
        "run_details",
    }
)
#: Label fields: short machine labels only (``stop_topic:legal``, ``WRITE_BLOCKED_AMBIGUOUS``).
#: They are checked against ``_LABEL`` instead of the free-text patterns, so a label such as
#: ``pk_partner_account`` is not mistaken for an API key.
LABEL_FIELDS = frozenset(
    {
        "outcome",
        "action",
        "risk_level",
        "reasons",
        "topic",
        "flags",
        "redaction_kinds",
        "error_code",
        "tool",
        "mode",
        "status",
        "ledger_status",
        "human_review_reason",
    }
)
#: A short machine label (decision types, topics, flags, reasons). Config names that end up in
#: labels are validated against it at load time (``saf_core.config``).
LABEL_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,63}$")
_DECISION_TYPE = LABEL_PATTERN
_LABEL = LABEL_PATTERN
_LUHN_CANDIDATE = re.compile(r"(?<![\w-])(?:\d[ -]?){12,18}\d(?![\w-])")
# National notation without "+": (202) 555-0143, 202-555-0143, 202.555.0143 (free text only).
_BARE_PHONE = re.compile(r"(?<![\w.+-])(?:\(\d{3}\)\s?|\d{3}[-. ])\d{3}[-. ]\d{4}(?![\w-])")
#: Only searched for ("is there one?"), so each looks at a run of characters once, from its start
#: (linear on hostile text).
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", EMAIL),
    ("phone", re.compile(r"(?<![\w+])\+\d(?:[ ().-]{0,2}\d){7,14}(?![\w])")),
    ("uri_credentials", re.compile(r"(?<=[a-z0-9+.-])://[^/\s:@]++:[^/\s@]++@", re.I)),
    (
        "connection_string",
        re.compile(r"\b(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|mariadb|redis|amqps?)://", re.I),
    ),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.I)),
    # the first "eyJ" at a word boundary in a run of token characters decides for the whole run
    (
        "jwt",
        re.compile(
            r"(?<![A-Za-z0-9_-])(?>(?:[A-Za-z0-9_-]*?-)??(?<!\w)eyJ)"
            r"[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}"
        ),
    ),
    # Prefixed API keys and private-app / personal access tokens (pat-…, sk-…, ghp_…, xoxb-…).
    (
        "api_token",
        re.compile(
            # token-like: 16+ characters after the prefix, at least one of them a digit
            # the first prefix of a run decides for the whole run
            r"(?<![A-Za-z0-9_-])(?>(?:[A-Za-z0-9_-]*?[-_])??"
            r"(?:pat|sk|pk|rk|ghp|gho|ghs|ghu|xox[abprs])[-_])"
            r"(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{16,}"
        ),
    ),
    ("aws_key", re.compile(r"\bA(?:KIA|SIA)[0-9A-Z]{16}\b")),
)


_LABEL_SECRET_PATTERNS = tuple((k, p) for k, p in _PATTERNS if k in ("api_token", "aws_key"))


class AuditZeroPIIViolationError(PersonalDataInAuditError):
    """An audit record would have carried raw PII or a secret (or an unknown field)."""

    code = "AUDIT_ZERO_PII_VIOLATION"


@dataclass(frozen=True)
class ChainVerdict:
    tenant_id: str
    entries: int
    first_broken_decision_id: int | None
    pii_violation_decision_ids: tuple[int, ...] = ()
    anchor_ok: bool = True  # False: an anchor saved earlier is gone (a deleted tail)

    @property
    def chain_ok(self) -> bool:
        return self.first_broken_decision_id is None

    @property
    def ok(self) -> bool:
        return self.chain_ok and self.anchor_ok and not self.pii_violation_decision_ids


@dataclass(frozen=True)
class ChainAnchor:
    """``(head, count)`` saved earlier from ``chain_head`` outside the database. Without it a
    removed tail (the newest entries) is not detectable: the remaining chain still verifies."""

    expected_head: str | None = None
    expected_count: int | None = None


def _strings(value: object) -> list[str]:
    """Every string inside ``value`` (mapping keys included), at any depth."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [text for k, v in value.items() for text in (str(k), *_strings(v))]
    if isinstance(value, list | tuple | set | frozenset):
        return [text for item in value for text in _strings(item)]
    return []


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _is_card_number(candidate: str) -> bool:
    digits = re.sub(r"\D", "", candidate)
    return 13 <= len(digits) <= 19 and _luhn(digits)


def _digits_kind(text: str) -> str | None:
    """Digit-only PII in free text: a Luhn-valid card number or a national phone number."""
    cards = (m.group(0) for m in _LUHN_CANDIDATE.finditer(text))
    if any(_is_card_number(c) for c in cards):
        return "card_number"
    return "phone" if _BARE_PHONE.search(text) else None


def pii_kind(text: str, *, id_field: bool = False) -> str | None:
    """The kind of PII or secret ``text`` contains, or ``None``. ``id_field``: an opaque
    identifier or hash, where long digit runs are expected and not checked as cards or phones."""
    kind = next((k for k, pattern in _PATTERNS if pattern.search(text)), None)
    if kind is not None or id_field:
        return kind
    return _digits_kind(text)


def _is_id_field(name: str) -> bool:
    """Opaque IDs and hash fields: a truncated hex hash is all digits and Luhn-valid about
    1 in 10,000 times, so only free-text fields get the digit-only checks."""
    return name in ID_FIELDS or name.endswith(("_hash", "_hashes"))


def _first_pii(name: str, value: object) -> str | None:
    if name in LABEL_FIELDS:
        return _first_non_label(value)
    id_field = _is_id_field(name)
    kinds = (pii_kind(text, id_field=id_field) for text in _strings(value))
    return next((k for k in kinds if k is not None), None)


def _first_non_label(value: object) -> str | None:
    """A label field holds labels only. Defence in depth: label-shaped secrets (prefixed or AWS
    keys) and card or phone numbers are refused there too."""
    for text in _strings(value):
        kind = "non_label_text" if not _LABEL.match(text) else _label_secret(text)
        if kind is not None:
            return kind
    return None


def label_violation(value: object) -> str | None:
    """The kind of problem a label-field value has (``non_label_text``, ``api_token``, …), or
    ``None``: the check an audit label field gets, also used for config names at load time."""
    return _first_non_label(value)


def _label_secret(text: str) -> str | None:
    found = next((k for k, p in _LABEL_SECRET_PATTERNS if p.search(text)), None)
    return found or _digits_kind(text)


def check_zero_pii(decision_type: str, fields: Mapping[str, object]) -> None:
    """Raise ``AuditZeroPIIViolationError`` unless the record is IDs, labels and hashes only."""
    if not _DECISION_TYPE.match(decision_type):
        raise AuditZeroPIIViolationError("decision_type must be a short label")
    unknown = sorted(set(fields) - AUDIT_FIELDS)
    if unknown:
        raise AuditZeroPIIViolationError(f"audit fields not allowlisted: {', '.join(unknown)}")
    for name, value in fields.items():
        kind = _first_pii(name, value)
        if kind is not None:
            raise AuditZeroPIIViolationError(f"audit field {name!r} contains a {kind}")


class AuditTrailWriter:
    """``about`` adds fields to each record, for example what led to the answer."""

    def __init__(
        self,
        db: Database,
        writer: WriterQueue | None = None,
        about: Callable[[Mapping[str, object]], Mapping[str, object]] | None = None,
    ) -> None:
        self.db = db
        self.writer = writer
        self.about = about

    def append(
        self,
        tenant_id: str,
        decision_type: str,
        fields: Mapping[str, object],
        run_id: str | None = None,
    ) -> str:
        """Check, then append one record to the tenant's chain; returns its ``entry_hash``."""
        record = dict(fields) if self.about is None else {**fields, **self.about(fields)}
        check_zero_pii(decision_type, record)

        def write(conn: sqlite3.Connection) -> str:
            return append_decision(
                conn,
                tenant_id=tenant_id,
                decision_type=decision_type,
                decision=record,
                run_id=run_id,
            )

        if self.writer is not None:
            return self.writer.submit(write).result()
        conn = self.db.connect("ledger")
        try:
            return write(conn)  # BEGIN IMMEDIATE inside append_decision
        finally:
            conn.close()

    def records_of(self, tenant_id: str, ticket_id: str) -> list[dict[str, object]]:
        """The stored records of one ticket, oldest first, with their number, run and time."""
        conn = self.db.connect("ledger")
        try:
            rows = conn.execute(
                "SELECT seq, run_id, decision_type, created_at, decision_json "
                "FROM audit_trail_decisions WHERE tenant_id = ? "
                "AND json_extract(decision_json, '$.ticket_id') = ? ORDER BY seq",
                (tenant_id, ticket_id),
            ).fetchall()
        finally:
            conn.close()
        names = ("seq", "run_id", "decision_type", "created_at")
        return [{**json.loads(row["decision_json"]), **{n: row[n] for n in names}} for row in rows]

    def verify_chain(self, tenant_id: str, anchor: ChainAnchor | None = None) -> ChainVerdict:
        """Recompute the chain and re-scan the stored records for raw PII; with an
        ``anchor`` also check that the anchored head and count are still there."""
        anchor = anchor or ChainAnchor()
        conn = self.db.connect("ledger")
        try:
            broken = first_chain_break(conn, tenant_id)
            anchor_ok = (
                verify_hash_chain(conn, tenant_id, anchor.expected_head, anchor.expected_count)
                or broken is not None
            )  # a break is reported by first_broken_decision_id
            rows = conn.execute(
                "SELECT seq, decision_json FROM audit_trail_decisions WHERE tenant_id = ? "
                "ORDER BY seq",
                (tenant_id,),
            ).fetchall()
        finally:
            conn.close()
        pii = tuple(int(seq) for seq, raw in rows if _stored_pii(str(raw)))
        return ChainVerdict(tenant_id, len(rows), broken, pii, anchor_ok)


def _stored_pii(raw: str) -> bool:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return pii_kind(raw) is not None
    if not isinstance(value, Mapping):
        return _first_pii("", value) is not None
    return any(_first_pii(str(k), v) is not None for k, v in value.items())
