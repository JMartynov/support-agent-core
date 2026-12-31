"""DEDUP_BASIC: probable duplicates and incident clusters from ``ticket_shadow``.

The shadow row keeps only hashes (Zero-PII): ``bucket`` = hashed contact and company refs,
``last_msg_hash`` = hash of the normalized subject + first message plus hashed keywords. Of a web
form only the longer values count: labels and master data repeat in every form.

- probable duplicate: the same contact opened an earlier ticket within the duplicate window about
  the same problem (flag only, never an auto-close). The same text, or enough of the same
  keywords; one is enough when the text itself is a follow-up ("any news?"), and a text that says
  it is another question is none;
  A common error code is a repeat as well;
- cluster: at least ``min_tickets`` tickets about the same problem within ``window_min`` minutes,
  from distinct companies → a common ``cluster_id`` and a parent-incident recommendation. The same
  problem is the same text, the same error code and a common keyword, or, once enough other tickets
  show which words are usual, the same version number and two common keywords or a very similar
  text. Words that many other tickets use do not count.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from saf_adapter_sdk import CanonicalTicketBundle
from saf_adapter_sdk.search import is_visible
from saf_storage_sqlite import Database

from ..config import ClusterRules
from ..guardrails.cut_text import TYPED, Reader
from ..guardrails.decoding import rule_text
from ..guardrails.normalize import one_line
from ..guardrails.web_form import is_form, problem_text
from ..models import DedupResult

_TAG_PREFIX = re.compile(r"^\s*(?:\[[^\]]{1,80}\]\s*|(?:re|fw|fwd|aw|wg)\s*:\s*)+", re.I)
_WORD = re.compile(r"[a-z][a-z0-9_]{3,}")
#: Words for the start and the end of a program that also occur as one word.
_COMPOUND = re.compile(r"(start|shut|boot)(?:up|down)")
_VERSION = re.compile(r"(?<![\w.-])\d{1,5}\.\d{1,5}(?:\.\d{1,5}){0,2}(?![\w-])")
#: "E-1042", "ERR_TIMEOUT"; not a licence, order or invoice reference.
_ERROR_CODE = re.compile(
    r"(?<![\w.-])(?!(?:[A-Z]{1,8}-)?(?:LIC|ORD|INV|PO|REF|SUB|CUST|KEY|TICKET|CASE)[A-Z]{0,5}-)"
    r"[A-Z][A-Z0-9]{0,20}(?:[-_][A-Z0-9]{1,20}){1,4}(?![\w-])"
)
#: Standards, ciphers and encodings that look like an error code: "SCRAM-SHA-256", "UTF-8",
#: "X-509". The name comes with its number or first, so "ERR_SSL_PROTOCOL" stays an error code.
_TECHNICAL = re.compile(
    r"(?<![A-Z])(?:AES|ANSI|CHACHA|CP|DES|DIN|EN|GMT|IEC|IEEE|IPV|ISO|KOI|LATIN|MD|PBKDF|PKCS|POLY|"
    r"RFC|RSA|SHA|SSL|SSLV|TLS|TLSV|UCS|UTC|UTF|WIN|WINDOWS|X)[-_]?\d"
    r"|^(?:AES|DHE|ECDHE|ECDSA|HMAC|RSA|SCRAM)[-_]"
)
_REDACTED = re.compile(r"\[REDACTED:[A-Z_]{1,40}\]")
_FOLLOW_UP = re.compile(
    r"\b(?:any\s(?:news|update|progress)|(?:i|we)\s(?:already\s)?(?:wrote|asked|reported|sent)\b"
    r"|as\s(?:i|we)\s(?:wrote|said|reported)|(?:my|our)\s(?:last|previous|earlier|first)\s"
    r"(?:mail|e-?mail|message|ticket|request)|follow(?:ing)?[ -]up|remind(?:er|ing)?"
    r"|still\s(?:waiting|no\s(?:answer|reply)))\b",
    re.I,
)
#: Stronger than ``_OTHER_QUESTION``: "a new request because nobody answered".
_NO_ANSWER = re.compile(
    r"\b(?:(?:nobody|no\s?one|none\sof\syou|you\s(?:never|did\snot|didn't|have\snot|haven't))\s"
    r"(?:\w{1,12}\s){0,2}(?:answer|repl|respon|react)\w{0,4}"
    r"|(?:no|never|not|without|\w{2,8}n't)\s(?:\w{1,12}\s){0,3}(?:answer|reply|replies|response|heard)\s"
    # A program can give "no response" as well, so a person or a request has to be named.
    r"(?:\w{1,12}\s){0,2}(?:from\s(?:you|your|anyone|anybody|someone|support)|yet|so\sfar|"
    r"to\s(?:my|our)\s(?:\w{1,12}\s)?(?:e?-?mails?|requests?|messages?|tickets?|questions?)))\b",
    re.I,
)
_OTHER_QUESTION = re.compile(
    r"\b(?:another|a\s(?:different|new|second|separate|further)|one\smore|an\s(?:unrelated|other))"
    r"\s(?:question|problem|issue|topic|matter|request)\b",
    re.I,
)
#: Entries of the keyword list that are no plain keyword hash.
_VERSION_SIGN, _ERROR_SIGN, _FLAG_SIGN = "@", "#", "~"
_IS_FOLLOW_UP, _IS_OTHER = "~followup", "~other"
#: Share of the shorter text's keywords two tickets must have in common.
DUPLICATE_SHARE, CLUSTER_SHARE = 1 / 3, 0.5
#: Keywords in common: for a duplicate; in a cluster without a marker, with the same version
#: number, and with the same error code.
_MIN_DUPLICATE, _MIN_CLUSTER, _MIN_WITH_VERSION, _MIN_WITH_ERROR = 2, 4, 2, 1
#: A keyword that more than this share of the other tickets has says nothing; the share is known
#: only from ``_MIN_BASELINE`` other tickets on.
_COMMON_SHARE, _MIN_BASELINE = 0.2, 10
#: Tickets of the time window that are compared, the nearest in time first (the comparison grows
#: with the square of their number).
_MAX_NEAR = 300
_STOP = frozenset(
    [
        "this",
        "that",
        "with",
        "from",
        "have",
        "been",
        "still",
        "same",
        "after",
        "before",
        "about",
        "today",
        "morning",
        "would",
        "could",
        "please",
        "help",
        "urgent",
        "urgently",
        "error",
        "fails",
        "failed",
        "failing",
        "problem",
        "issue",
        "working",
        "stopped",
        "thanks",
        "again",
        "there",
        "their",
        "when",
        "what",
        "which",
        "while",
        "minutes",
        "hour",
        "hours",
        "days",
        "week",
    ]
)
_UPSERT = """
INSERT INTO ticket_shadow (tenant_id, ticket_id, etag, external_updated_at, assigned_staff_ref,
    group_ref, is_vip, is_legal_or_billing_hold, acl_scope, bucket, last_msg_hash)
VALUES (:tenant, :ticket, :etag, :created, :staff, :dept, :vip, :hold, :acl, :bucket, :hash)
ON CONFLICT (tenant_id, ticket_id) DO UPDATE SET etag = excluded.etag,
    external_updated_at = excluded.external_updated_at, bucket = excluded.bucket,
    last_msg_hash = CASE WHEN :trimmed THEN ticket_shadow.last_msg_hash
        ELSE excluded.last_msg_hash END, is_vip = excluded.is_vip,
    is_legal_or_billing_hold = excluded.is_legal_or_billing_hold, acl_scope = excluded.acl_scope
"""


def _h(value: str, size: int = 16) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:size]


def person_mark(subject_ref: str) -> str:
    """How ``bucket`` begins for the tickets of this person."""
    return f"{_h(subject_ref)}|"


def _stem(word: str) -> str:
    word = _COMPOUND.sub(r"\1", word)
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def keywords(text: str) -> frozenset[str]:
    words = {_stem(w) for w in _WORD.findall(text.lower()) if w not in _STOP}
    return frozenset(_h(w, 8) for w in words if w not in _STOP)


def _error_codes(text: str) -> list[str]:
    return [code for code in _ERROR_CODE.findall(text) if not _TECHNICAL.search(code)]


def fingerprint(subject: str, message: str) -> frozenset[str]:
    """Hashed keywords and markers of a ticket, and what it says about earlier tickets. The
    subject of a web form is the same for every form, so it is left out."""
    plain = problem_text(message)
    if not is_form(message):
        plain = f"{subject}\n{plain}"
    whole = _REDACTED.sub(" ", f"{subject}\n{message}")
    found = {_VERSION_SIGN + _h(marker, 8) for marker in _VERSION.findall(whole)}
    found |= {_ERROR_SIGN + _h(marker, 8) for marker in _error_codes(whole)}
    if _NO_ANSWER.search(plain):
        found.add(_IS_FOLLOW_UP)
    elif _OTHER_QUESTION.search(plain):
        found.add(_IS_OTHER)
    elif _FOLLOW_UP.search(plain):
        found.add(_IS_FOLLOW_UP)
    return keywords(plain) | found


def clean_subject(subject: str) -> str:
    return _TAG_PREFIX.sub("", subject).strip()


def _subject_line(subject: str) -> str:
    return one_line(clean_subject(subject))


#: Readers of a subject that may be cut.
SUBJECT = Reader(_subject_line, TYPED.mask, _subject_line)
RULE_SUBJECT = Reader(lambda text: rule_text(clean_subject(text)), in_order=_subject_line)


@dataclass(frozen=True)
class ShadowRow:
    ticket_id: str
    created_at: datetime
    contact: str
    company: str
    text_hash: str
    keywords: frozenset[str]
    cluster_id: str | None

    @classmethod
    def parse(cls, row: tuple[str, str, str, str, str | None]) -> ShadowRow:
        ticket_id, created, bucket, digest, cluster = row
        contact, _, company = bucket.partition("|")
        text_hash, _, kws = digest.partition(";")
        return cls(
            ticket_id,
            datetime.fromisoformat(created),
            contact,
            company,
            text_hash,
            frozenset(k for k in kws.split(",") if k),
            cluster,
        )


def _same_requester_earlier(me: ShadowRow, other: ShadowRow, window: timedelta) -> bool:
    earlier = (other.created_at, other.ticket_id) < (me.created_at, me.ticket_id)
    return earlier and other.contact == me.contact and me.created_at - other.created_at <= window


def _plain(entries: Iterable[str]) -> frozenset[str]:
    signs = (_VERSION_SIGN, _ERROR_SIGN, _FLAG_SIGN)
    return frozenset(e for e in entries if e[0] not in signs)


def _same(sign: str, mine: frozenset[str], theirs: frozenset[str]) -> bool:
    """A common version number or a common error code."""
    return any(entry[0] == sign for entry in mine & theirs)


class _Others:
    """How many of the other tickets have a keyword or a marker."""

    def __init__(self, rows: Iterable[ShadowRow]) -> None:
        others = list(rows)
        self._size = len(others)
        self._counts = Counter(entry for row in others for entry in row.keywords)

    def distinctive(self, entries: Iterable[str]) -> frozenset[str]:
        """Without what many tickets have, such as the name of the product."""
        limit = self._size * _COMMON_SHARE
        return frozenset(e for e in entries if not self.known or self._counts[e] <= limit)

    @property
    def known(self) -> bool:
        """Are there enough other tickets to tell a usual word from a telling one?"""
        return self._size >= _MIN_BASELINE


def _share(mine: frozenset[str], theirs: frozenset[str]) -> float:
    return len(mine & theirs) / max(1, min(len(mine), len(theirs)))


def _repeats(me: ShadowRow, other: ShadowRow, others: _Others) -> bool:
    """Is ``me`` about the problem of the earlier ticket of the same requester?"""
    if me.text_hash == other.text_hash or _same(
        _ERROR_SIGN, others.distinctive(me.keywords), other.keywords
    ):
        return True
    mine, theirs = _plain(me.keywords), _plain(other.keywords)
    shared = len(mine & theirs)
    if _IS_OTHER in me.keywords:
        return False
    if _IS_FOLLOW_UP in me.keywords:
        return shared > 0
    enough = min(_MIN_DUPLICATE, len(mine), len(theirs))
    return 0 < enough <= shared and _share(mine, theirs) >= DUPLICATE_SHARE


def _same_incident(me: ShadowRow, other: ShadowRow, baseline: bool) -> bool:
    """Both rows hold their distinctive entries only. Without a baseline the usual words of the
    product look telling, so then only the same text or the same error code counts."""
    if me.text_hash == other.text_hash:
        return True
    words, their_words = _plain(me.keywords), _plain(other.keywords)
    shared = len(words & their_words)
    if _same(_ERROR_SIGN, me.keywords, other.keywords):
        return shared >= _MIN_WITH_ERROR
    if not baseline:
        return False
    if _same(_VERSION_SIGN, me.keywords, other.keywords):
        return shared >= _MIN_WITH_VERSION
    return shared >= _MIN_CLUSTER and _share(words, their_words) >= CLUSTER_SHARE


def _incident_group(me: ShadowRow, near: list[ShadowRow], others: _Others) -> list[ShadowRow]:
    nearest = sorted(near, key=lambda r: (abs(r.created_at - me.created_at), r.ticket_id))
    left = [replace(r, keywords=others.distinctive(r.keywords)) for r in nearest[:_MAX_NEAR]]
    group = [r for r in left if r.ticket_id == me.ticket_id]
    left = [r for r in left if r.ticket_id != me.ticket_id]
    for one in group:  # grows while it is read
        new = [r for r in left if _same_incident(one, r, others.known)]
        left = [r for r in left if r not in new]
        group += new
    return group


class DedupEngine:
    def __init__(self, db: Database, rules: ClusterRules) -> None:
        self._db = db
        self._rules = rules

    def record(self, tenant_id: str, bundle: CanonicalTicketBundle, first_message: str) -> None:
        """Upsert the ticket's shadow row. When the thread was trimmed (older entries omitted),
        ``first_message`` is not the real first message, so a stored fingerprint is kept and the
        ticket stays in its duplicate/cluster group."""
        subject = clean_subject(bundle.subject)
        text = f"{subject}\n{first_message}".strip()
        digest = f"{_h(text.lower())};{','.join(sorted(fingerprint(subject, first_message)))}"
        bucket = f"{person_mark(bundle.requester_ref or '')}{_h(bundle.organization_ref or '')}"
        params = {
            "tenant": tenant_id,
            "ticket": bundle.ticket_id,
            "etag": bundle.version_token,
            "created": bundle.created_at.isoformat(),
            "staff": bundle.assigned_staff_ref,
            "dept": bundle.group_ref,
            "vip": int(bundle.is_vip),
            "hold": int(bundle.is_legal_or_billing_hold),
            "acl": bundle.acl_scope,
            "bucket": bucket,
            "hash": digest,
            "trimmed": int(bundle.older_entries_omitted > 0),
        }
        self._execute(_UPSERT, params)

    def _execute(self, sql: str, params: Mapping[str, object]) -> None:
        conn = self._db.connect("default")
        try:
            conn.execute(sql, params)
        finally:
            conn.close()

    def _rows(self, tenant_id: str, acl_scopes: tuple[str, ...]) -> list[ShadowRow]:
        """Only what ``acl_scopes`` may see: a hidden ticket must change no answer."""
        conn = self._db.connect("default")
        try:
            rows = conn.execute(
                "SELECT acl_scope, ticket_id, external_updated_at, bucket, last_msg_hash, "
                "cluster_id "
                "FROM ticket_shadow WHERE tenant_id = ? AND bucket IS NOT NULL "
                "AND last_msg_hash IS NOT NULL",
                (tenant_id,),
            ).fetchall()
        finally:
            conn.close()
        return [ShadowRow.parse(tuple(r)[1:]) for r in rows if is_visible(r[0], acl_scopes)]

    def evaluate(
        self,
        tenant_id: str,
        ticket_id: str,
        acl_scopes: tuple[str, ...],
        only: frozenset[str] | None = None,
    ) -> DedupResult:
        """``only``: compare with these tickets, for test runs. ``None``: with all."""
        rows = self._rows(tenant_id, acl_scopes)
        if only is not None:
            rows = [r for r in rows if r.ticket_id in only]
        me = next((r for r in rows if r.ticket_id == ticket_id), None)
        if me is None:
            return DedupResult()
        cluster = self._cluster(me, rows)
        if cluster is not None:
            self._store_cluster(tenant_id, ticket_id, cluster)
        return DedupResult(
            probable_duplicate_of=self._duplicate_of(me, rows),
            cluster_id=cluster,
            recommend_parent_incident=cluster is not None,
        )

    def _duplicate_of(self, me: ShadowRow, rows: list[ShadowRow]) -> str | None:
        if me.contact == _h(""):
            return None  # no requester: nothing to compare
        window = timedelta(hours=self._rules.duplicate_window_hours)
        others = _Others(r for r in rows if r.contact != me.contact)
        for other in sorted(rows, key=lambda r: (r.created_at, r.ticket_id)):
            if _same_requester_earlier(me, other, window) and _repeats(me, other, others):
                return other.ticket_id
        return None

    def _cluster(self, me: ShadowRow, rows: list[ShadowRow]) -> str | None:
        """The first ticket's text hash names the cluster, so all its tickets get the same id.
        A ticket belongs to it through any ticket of the group, not only through the first."""
        window = timedelta(minutes=self._rules.window_min)
        near = [r for r in rows if abs(r.created_at - me.created_at) <= window]
        inside = {r.ticket_id for r in near}
        others = _Others(r for r in rows if r.ticket_id not in inside)
        group = _incident_group(me, near, others)
        companies = {r.company for r in group}
        enough = len(group) >= self._rules.min_tickets
        distinct = not self._rules.distinct_companies or len(companies) >= self._rules.min_tickets
        if not (enough and distinct):
            return None
        first = min(group, key=lambda r: (r.created_at, r.ticket_id))
        return f"cluster_{first.text_hash[:12]}"

    def _store_cluster(self, tenant_id: str, ticket_id: str, cluster_id: str) -> None:
        self._execute(
            "UPDATE ticket_shadow SET cluster_id = :cluster WHERE tenant_id = :tenant "
            "AND ticket_id = :ticket",
            {"cluster": cluster_id, "tenant": tenant_id, "ticket": ticket_id},
        )
