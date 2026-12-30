"""Curated KB Review Queue: protection against knowledge poisoning.

An operator correction is stored in ``feedback_events`` only after every string in it (keys and
values) went through ``strip_pii``. A solution proposed from it becomes a ``knowledge_chunks`` row
with ``status='draft'`` and ``source_type='approved_solution'`` (never ``active``, never a closed
ticket) and an explicit ``acl_scope``. Search only serves ``active`` chunks, so a candidate is
invisible until a registered approver reads it and types their passphrase in ``kb approve``
(``approval_cli``); only then is it exported, masked, to the golden-eval staging file. ``reject``
removes a draft, ``deprecate`` withdraws an approved one. Every decision is recorded in
``feedback_events`` and in the hash-chained audit trail (ids and labels only).

Feedback derived from a data subject carries its ``subject_ref``: the feedback event (and every
decision event of its candidate) is linked to the subject in ``saf_feedback_subjects``, so GDPR
erasure removes them together with the candidate and its staging line.

Queue items have chunk ids ``kbq-<feedback id>-<UTC timestamp>-<random suffix>``: feedback ids and
``knowledge_chunks.id`` row ids can be reused after a reject or a GDPR erasure (``INTEGER PRIMARY
KEY`` without ``AUTOINCREMENT``), so ``show``, ``approve``, ``reject`` and ``deprecate`` take this
chunk id — never a row id — and a decision can only reach the item the reviewer looked at. The
timestamp and suffix keep a new candidate apart from an erased or rejected one. The helpdesk
knowledge sync neither overwrites nor deprecates queue items. ``approve`` commits, writes the
audit record and only then exports to staging; a failed export (``StagingExportError``) leaves
an approved, audited candidate.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from saf_storage_sqlite import Database

from ..guardrails.pii_strip import mask
from ..guardrails.prompt_boundary import detect_prompt_injection
from ..memory.subject_links import (
    StagingExport,
    link_feedback,
    record_export,
    safe_staging_path,
    subject_of_feedback,
)
from ..reliability.audit_trail import AuditTrailWriter
from ..replies.rights import APPROVE_ARTICLES
from .article_text import unseen, with_line_breaks
from .engine import QUEUE_PREFIX, one_form

if TYPE_CHECKING:  # the MCP server loads this module, and must not load the approvers
    from ..replies.approvers import ApproverFile, PersonApprover

STAGING_EVAL_SET = "kb_candidates_staging_v1"
StatusFilter = Literal["draft", "active", "deprecated", "all"]
_LABEL = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
_LANGUAGE = re.compile(r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
_ACL_SCOPE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_MAX_TITLE, _MAX_BODY, _MAX_REASON = 200, 8000, 500
_COLUMNS = (
    "id, chunk_id, status, source_type, visibility, acl_scope, language, title, approved_by, "
    "effective_from, effective_to, product_version, source_updated_at, subject_ref"
)
_CHUNK_ID = re.compile(r"^kbq-[0-9]{1,18}-[0-9]{8}T[0-9]{12}Z-[0-9a-f]{8}$")
_IS_QUEUE_ITEM = f"substr(chunk_id, 1, {len(QUEUE_PREFIX)}) = '{QUEUE_PREFIX}'"


class ReviewQueueError(Exception):
    """Base class; messages hold ids and labels only."""


class ReviewValidationError(ReviewQueueError, ValueError):
    """A missing or malformed reviewer, date, version, reason or article."""

    def __init__(self, message: str, reason: str = "not_valid") -> None:
        super().__init__(message)
        self.reason = reason  # label, for a caller that explains it in its own words


class CandidateNotFoundError(ReviewQueueError, LookupError):
    pass


class StagingExportError(ReviewQueueError):
    """The candidate was approved and audited, but its golden-staging line was not written."""


class DecisionAuditError(ReviewQueueError):
    """The decision was committed, but its audit record could not be written."""


class InvalidTransitionError(ReviewQueueError):
    """E.g. approving an active chunk or rejecting an approved one."""


def strip_pii_json(value: object) -> object:
    """Mask every string of a JSON-like value, keys included."""
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, dict):
        return {mask(str(k)): strip_pii_json(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [strip_pii_json(v) for v in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return mask(str(value))


def check_chunk_id(value: str) -> str:
    """A queue chunk id as ``kb list``/``kb show`` print it (``kbq-<fid>-<timestamp>-<suffix>``)."""
    if not isinstance(value, str) or not _CHUNK_ID.match(value):
        raise ReviewValidationError("id must be a queue chunk id (kbq-...) as kb list prints it")
    return value


def text_hash(title: str, body: str) -> str:
    return hashlib.sha256(f"{title}\n{body}".encode()).hexdigest()


def check_label(value: str | None, name: str) -> str:
    if value is None or not _LABEL.match(value):
        raise ReviewValidationError(f"{name} must be a snake_case role label")
    return value


@dataclass(frozen=True)
class Feedback:
    action: str  # label, e.g. "corrected_draft"
    corrected: object  # JSON-serialisable operator correction (masked before storage)
    reviewer_role: str | None = None
    run_id: str | None = None
    subject_ref: str | None = None  # set when the correction derives from a data subject (GDPR)


@dataclass(frozen=True)
class Proposal:
    title: str
    body: str
    acl_scope: str  # required: who may see the solution once approved (no implicit "everyone")
    language: str = "en"
    visibility: Literal["public", "internal"] = "internal"
    product_version: str | None = None
    subject_ref: str | None = None  # default: the subject of the feedback event (GDPR)


@dataclass(frozen=True)
class Approval:
    reviewer: str
    effective_from: datetime
    effective_to: datetime | None = None
    product_version: str | None = None
    #: ``None``: as proposed. A public article can support a reply to a customer.
    visibility: Literal["public", "internal"] | None = None


@dataclass(frozen=True)
class _Decision:
    name: str  # audit decision type and action label
    status: str
    approved_by: str | None = None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class KbCandidate:
    id: int
    chunk_id: str
    status: str
    source_type: str
    visibility: str
    acl_scope: str | None
    language: str
    title: str
    approved_by: str | None
    effective_from: str | None
    effective_to: str | None
    product_version: str | None
    created_at: str
    subject_ref: str | None = None

    def as_dict(self) -> dict[str, object]:
        """Listing form: no body, title masked once more on the way out."""
        return {
            "id": self.id,
            "chunk_id": self.chunk_id,
            "status": self.status,
            "source_type": self.source_type,
            "visibility": self.visibility,
            "acl_scope": self.acl_scope,
            "language": self.language,
            "title": mask(self.title),
            "approved_by": self.approved_by,
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "product_version": self.product_version,
            "created_at": self.created_at,
        }


def _candidate(row: sqlite3.Row) -> KbCandidate:
    return KbCandidate(
        id=int(row["id"]),
        chunk_id=row["chunk_id"],
        status=row["status"],
        source_type=row["source_type"],
        visibility=row["visibility"],
        acl_scope=row["acl_scope"],
        language=row["language"],
        title=row["title"],
        approved_by=row["approved_by"],
        effective_from=row["effective_from"],
        effective_to=row["effective_to"],
        product_version=row["product_version"],
        created_at=row["source_updated_at"],
        subject_ref=row["subject_ref"],
    )


def _aware(value: datetime, name: str) -> str:
    if value.tzinfo is None:
        raise ReviewValidationError(f"{name} needs a timezone")
    return value.astimezone(UTC).isoformat()


def check_approval(approval: Approval) -> tuple[str, str | None]:
    """The dates to store, or ``ReviewValidationError``."""
    check_label(approval.reviewer, "reviewer")
    start = _aware(approval.effective_from, "effective_from")
    end = _aware(approval.effective_to, "effective_to") if approval.effective_to else None
    if approval.effective_to is not None and approval.effective_to <= approval.effective_from:
        raise ReviewValidationError("effective_to must be after effective_from")
    if approval.product_version is not None and not _VERSION.match(approval.product_version):
        raise ReviewValidationError("product_version must be a short version label")
    return start, end


def _within(text: str, limit: int) -> bool:
    return 0 < len(text) <= limit


def _checked_text(proposal: Proposal) -> tuple[str, str]:
    """Characters first: a hidden one could split what the masking and the last rule look for."""
    raw = with_line_breaks(proposal.title).replace("\n", " "), with_line_breaks(proposal.body)
    hidden = unseen("".join(raw))
    if hidden:
        raise ReviewValidationError(
            f"title or body holds characters that nobody sees: {hidden}", "hidden_characters"
        )
    title, body = (mask(one_form(text)).strip() for text in raw)
    _check_length(title, body)
    if detect_prompt_injection(f"{title}\n{body}"):
        raise ReviewValidationError("the proposal contains prompt-injection signals")
    return title, body


def _check_length(title: str, body: str) -> None:
    if not (_within(title, _MAX_TITLE) and _within(body, _MAX_BODY)):
        raise ReviewValidationError(
            f"title (1-{_MAX_TITLE}) and body (1-{_MAX_BODY} characters) are required"
        )


def check_proposal(proposal: Proposal) -> tuple[str, str]:
    """Title and body as they are stored, or ``ReviewValidationError``."""
    title, body = _checked_text(proposal)
    if not _LANGUAGE.match(proposal.language):
        raise ReviewValidationError("language must be a language code")
    if not isinstance(proposal.acl_scope, str) or not _ACL_SCOPE.match(proposal.acl_scope):
        raise ReviewValidationError("acl_scope is required (a scope label)", "scope_not_usable")
    if proposal.product_version is not None and not _VERSION.match(proposal.product_version):
        raise ReviewValidationError("product_version must be a short version label")
    return title, body


def _as_stored(proposal: Proposal) -> Proposal:
    title, body = check_proposal(proposal)
    return replace(proposal, title=title, body=body)


class ReviewQueue:
    def __init__(
        self,
        db: Database,
        *,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        audit: AuditTrailWriter | None = None,
        staging_path: Path | None = None,
    ) -> None:
        self._db = db
        #: Set it before ``approve``; nothing else needs it.
        self.approvers: ApproverFile | None = None
        self._clock = clock
        self._audit = audit or AuditTrailWriter(db)
        self.staging_path = staging_path

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._db.connect("default")
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        finally:
            conn.close()

    def _new_suffix(self) -> str:
        """Random part of a new chunk id (8 hex digits)."""
        return secrets.token_hex(4)

    def _now(self) -> str:
        return _aware(self._clock(), "clock")

    # ------------------------------------------------------------------ feedback

    def _insert_feedback(self, conn: sqlite3.Connection, tenant_id: str, feedback: Feedback) -> int:
        check_label(feedback.action, "action")
        if feedback.reviewer_role is not None:
            check_label(feedback.reviewer_role, "reviewer_role")
        corrected = json.dumps(strip_pii_json(feedback.corrected), sort_keys=True)
        cursor = conn.execute(
            "INSERT INTO feedback_events (tenant_id, run_id, action, corrected_json, "
            "reviewer_role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                tenant_id,
                feedback.run_id,
                feedback.action,
                corrected,
                feedback.reviewer_role,
                self._now(),
            ),
        )
        feedback_id = int(cursor.lastrowid or 0)
        if feedback.subject_ref is not None:
            link_feedback(conn, tenant_id, feedback_id, feedback.subject_ref)
        return feedback_id

    def record_feedback(self, tenant_id: str, feedback: Feedback) -> int:
        """Store an operator correction, PII-masked; returns the feedback id."""
        with self._tx() as conn:
            return self._insert_feedback(conn, tenant_id, feedback)

    # ------------------------------------------------------------------ candidates

    def propose(self, tenant_id: str, feedback_id: int, proposal: Proposal) -> KbCandidate:
        """Create the draft candidate of a feedback event (exported to staging on approval)."""
        checked = _as_stored(proposal)
        with self._tx() as conn:
            return self._insert_candidate(conn, tenant_id, feedback_id, checked)

    def propose_once(
        self, tenant_id: str, feedback: Feedback, proposal: Proposal
    ) -> tuple[KbCandidate, bool]:
        """Feedback and draft in one step, and whether the same one was there before (a draft or
        an approved article). Two programs cannot both store it, and a crash leaves nothing."""
        checked = _as_stored(proposal)
        with self._tx() as conn:
            same = _same_article(conn, (tenant_id, feedback.subject_ref, self._now()), checked)
            if same is not None:
                return self._get(conn, tenant_id, same), True
            number = self._insert_feedback(conn, tenant_id, feedback)
            return self._insert_candidate(conn, tenant_id, number, checked), False

    def _insert_candidate(
        self, conn: sqlite3.Connection, tenant_id: str, feedback_id: int, proposal: Proposal
    ) -> KbCandidate:
        """``proposal``: checked and masked."""
        stamp = f"{self._clock().astimezone(UTC):%Y%m%dT%H%M%S%fZ}"
        chunk_id = check_chunk_id(f"{QUEUE_PREFIX}{feedback_id}-{stamp}-{self._new_suffix()}")
        subject = _proposal_subject(conn, tenant_id, feedback_id, proposal)
        _require_no_candidate(conn, tenant_id, feedback_id)
        try:
            conn.execute(  # plain INSERT: a candidate can never overwrite an existing chunk
                "INSERT INTO knowledge_chunks (tenant_id, chunk_id, source_type, visibility, "
                "acl_scope, status, product_version, language, source_updated_at, "
                "source_hash, title, body, subject_ref) "
                "VALUES (?, ?, 'approved_solution', ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?)",
                (
                    tenant_id,
                    chunk_id,
                    proposal.visibility,
                    proposal.acl_scope,
                    proposal.product_version,
                    proposal.language,
                    self._now(),
                    text_hash(proposal.title, proposal.body),
                    proposal.title,
                    proposal.body,
                    subject,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise InvalidTransitionError(f"candidate {chunk_id} already exists") from exc
        return self._get(conn, tenant_id, chunk_id)

    def _export(self, candidate: KbCandidate, body: str) -> None:
        if self.staging_path is None:
            return
        path = safe_staging_path(self.staging_path)
        if path is None:
            raise ValueError("the staging file must be a .jsonl file inside its directory")
        line = {
            "eval_set": STAGING_EVAL_SET,
            "candidate_id": candidate.chunk_id,
            "feedback_id": feedback_of(candidate.chunk_id),
            "status": candidate.status,
            "language": candidate.language,
            "title": mask(candidate.title),
            "body": mask(body),
            "approved_by": candidate.approved_by,
            "created_at": candidate.created_at,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(line, sort_keys=True) + "\n")

    def _get(self, conn: sqlite3.Connection, tenant_id: str, chunk_id: str) -> KbCandidate:
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM knowledge_chunks WHERE tenant_id = ? "  # noqa: S608
            f"AND chunk_id = ? AND {_IS_QUEUE_ITEM}",
            (tenant_id, check_chunk_id(chunk_id)),
        ).fetchone()
        if row is None:
            raise CandidateNotFoundError(f"queue item {chunk_id} not found")
        return _candidate(row)

    def get(self, tenant_id: str, chunk_id: str) -> KbCandidate:
        with self._tx() as conn:
            return self._get(conn, tenant_id, chunk_id)

    def show(self, tenant_id: str, chunk_id: str) -> dict[str, object]:
        """What a reviewer approves: the listing fields plus the masked body, ``acl_scope`` and
        the source feedback id (never the subject reference)."""
        with self._tx() as conn:
            candidate = self._get(conn, tenant_id, chunk_id)
            body = _body(conn, candidate.id)
        return {
            **candidate.as_dict(),
            "body": mask(body),
            "feedback_id": feedback_of(candidate.chunk_id),
        }

    def list_items(self, tenant_id: str, status: StatusFilter = "draft") -> list[KbCandidate]:
        where = "" if status == "all" else "AND status = ?"
        params: tuple[object, ...] = (tenant_id,) if status == "all" else (tenant_id, status)
        conn = self._db.connect("default")
        try:
            rows = conn.execute(
                f"SELECT {_COLUMNS} FROM knowledge_chunks WHERE tenant_id = ? "  # noqa: S608
                f"AND {_IS_QUEUE_ITEM} {where} ORDER BY id",
                params,
            ).fetchall()
        finally:
            conn.close()
        return [_candidate(r) for r in rows]

    # ------------------------------------------------------------------ decisions

    def _transition(
        self, conn: sqlite3.Connection, tenant_id: str, chunk_id: str, expected: str
    ) -> KbCandidate:
        candidate = self._get(conn, tenant_id, chunk_id)
        if candidate.status != expected:
            raise InvalidTransitionError(
                f"queue item {chunk_id} is {candidate.status}, expected {expected}"
            )
        return candidate

    def _audit_decision(self, tenant_id: str, candidate: KbCandidate, decision: _Decision) -> None:
        """Runs after the decision's commit: a failure is raised as ``DecisionAuditError`` (the
        decision stands; for ``approve`` the staging export is then not written)."""
        try:
            self._audit.append(
                tenant_id,
                decision.name,
                {
                    "action": decision.name,
                    "kb_ids": [candidate.chunk_id],
                    "status": decision.status,
                    "approved_by": decision.approved_by,
                    **({"reasons": list(decision.reasons)} if decision.reasons else {}),
                },
            )
        except sqlite3.Error as exc:
            raise DecisionAuditError(
                f"{decision.name} of {candidate.chunk_id} committed, but its audit record failed"
                " (audit_write_failed)"
            ) from exc

    def check_staging(self) -> None:
        if self.staging_path is not None and safe_staging_path(self.staging_path) is None:
            raise ReviewValidationError(
                "the staging file must be a .jsonl file inside its directory"
            )

    def _require_approver(self, approver: PersonApprover) -> None:
        if self.approvers is None:
            raise ReviewValidationError("approving needs the approver file")
        self.approvers.require(approver, [APPROVE_ARTICLES])

    def approve(
        self, tenant_id: str, chunk_id: str, approval: Approval, approver: PersonApprover
    ) -> KbCandidate:
        """``approver`` has the right in the approver file, whatever the object says;
        ``ReplyRefused`` otherwise. ``approval_cli`` asks for the passphrase."""
        start, end = check_approval(approval)
        self.check_staging()
        with self._tx() as conn:
            self._require_approver(approver)
            candidate = self._transition(conn, tenant_id, chunk_id, "draft")
            row_id = candidate.id
            conn.execute(
                "UPDATE knowledge_chunks SET status = 'active', approved_by = ?, "
                "effective_from = ?, effective_to = ?, "
                "product_version = COALESCE(?, product_version), "
                "visibility = COALESCE(?, visibility) WHERE id = ?",
                (
                    approval.reviewer,
                    start,
                    end,
                    approval.product_version,
                    approval.visibility,
                    row_id,
                ),
            )
            self._insert_feedback(
                conn,
                tenant_id,
                Feedback(
                    "kb_approve",
                    {"kb_id": candidate.chunk_id},
                    approval.reviewer,
                    subject_ref=candidate.subject_ref,
                ),
            )
            approved = self._get(conn, tenant_id, chunk_id)
            body = _body(conn, row_id)
            if self.staging_path is not None and approved.subject_ref is not None:
                export = StagingExport(
                    tenant_id, approved.chunk_id, approved.subject_ref, self.staging_path
                )
                record_export(conn, export)
        proof = (f"approver:{approver.approver_id}", f"approver_key:{approver.fingerprint}")
        self._audit_decision(
            tenant_id,
            approved,
            _Decision("kb_approve", "active", approval.reviewer, proof),
        )
        try:
            self._export(approved, body)
        except (OSError, ValueError) as exc:
            raise StagingExportError(
                f"queue item {chunk_id} approved, but the staging export failed"
            ) from exc
        return approved

    def reject(self, tenant_id: str, chunk_id: str, reason: str) -> KbCandidate:
        """Remove a draft (the CHECK constraint has no ``rejected`` status); the masked reason
        stays in ``feedback_events``."""
        text = mask(reason).strip()
        if not text or len(text) > _MAX_REASON:
            raise ReviewValidationError(f"reason must be 1-{_MAX_REASON} characters")
        with self._tx() as conn:
            candidate = self._transition(conn, tenant_id, chunk_id, "draft")
            conn.execute("DELETE FROM knowledge_chunks WHERE id = ?", (candidate.id,))
            self._insert_feedback(
                conn,
                tenant_id,
                Feedback(
                    "kb_reject",
                    {"kb_id": candidate.chunk_id, "reason": text},
                    subject_ref=candidate.subject_ref,
                ),
            )
        self._audit_decision(tenant_id, candidate, _Decision("kb_reject", "rejected"))
        return candidate

    def deprecate(self, tenant_id: str, chunk_id: str) -> KbCandidate:
        with self._tx() as conn:
            candidate = self._transition(conn, tenant_id, chunk_id, "active")
            conn.execute(
                "UPDATE knowledge_chunks SET status = 'deprecated' WHERE id = ?", (candidate.id,)
            )
            self._insert_feedback(
                conn,
                tenant_id,
                Feedback(
                    "kb_deprecate",
                    {"kb_id": candidate.chunk_id},
                    subject_ref=candidate.subject_ref,
                ),
            )
            deprecated = self._get(conn, tenant_id, chunk_id)
        self._audit_decision(tenant_id, deprecated, _Decision("kb_deprecate", "deprecated"))
        return deprecated


def _body(conn: sqlite3.Connection, row_id: int) -> str:
    row = conn.execute("SELECT body FROM knowledge_chunks WHERE id = ?", (row_id,)).fetchone()
    return str(row["body"]) if row is not None else ""


def _same_article(
    conn: sqlite3.Connection, whose: tuple[str, str | None, str], proposal: Proposal
) -> str | None:
    """``whose``: tenant, customer and the time now. An expired article is not found by the search,
    so it does not count."""
    tenant_id, subject_ref, now = whose
    row = conn.execute(
        "SELECT chunk_id FROM knowledge_chunks WHERE tenant_id = ? AND subject_ref IS ? "  # noqa: S608
        "AND source_hash = ? AND acl_scope = ? AND language = ? "
        "AND (effective_to IS NULL OR julianday(effective_to) >= julianday(?)) "
        f"AND status IN ('draft', 'active') AND {_IS_QUEUE_ITEM} ORDER BY id",
        (
            tenant_id,
            subject_ref,
            text_hash(proposal.title, proposal.body),
            proposal.acl_scope,
            proposal.language,
            now,
        ),
    ).fetchone()
    return None if row is None else str(row["chunk_id"])


def _proposal_subject(
    conn: sqlite3.Connection, tenant_id: str, feedback_id: int, proposal: Proposal
) -> str | None:
    """The candidate's data subject: the feedback's, or the proposal's (then linked to the
    feedback too). Two different subjects are refused."""
    _require_feedback(conn, tenant_id, feedback_id)
    linked = subject_of_feedback(conn, tenant_id, feedback_id)
    if linked is None:
        if proposal.subject_ref is not None:
            link_feedback(conn, tenant_id, feedback_id, proposal.subject_ref)
        return proposal.subject_ref
    if proposal.subject_ref not in (None, linked):
        raise ReviewValidationError("the proposal's subject differs from the feedback's subject")
    return linked


def _require_feedback(conn: sqlite3.Connection, tenant_id: str, feedback_id: int) -> None:
    found = conn.execute(
        "SELECT 1 FROM feedback_events WHERE tenant_id = ? AND id = ?", (tenant_id, feedback_id)
    ).fetchone()
    if found is None:
        raise CandidateNotFoundError(f"feedback {feedback_id} not found")


def feedback_of(chunk_id: str) -> int:
    """The feedback id in a queue chunk id ``kbq-<feedback id>-<timestamp>-<suffix>``."""
    return int(chunk_id.removeprefix(QUEUE_PREFIX).split("-", 1)[0])


def _require_no_candidate(conn: sqlite3.Connection, tenant_id: str, feedback_id: int) -> None:
    """One candidate per feedback event."""
    prefix = f"{QUEUE_PREFIX}{feedback_id}-"
    found = conn.execute(
        "SELECT 1 FROM knowledge_chunks WHERE tenant_id = ? AND substr(chunk_id, 1, ?) = ?",
        (tenant_id, len(prefix), prefix),
    ).fetchone()
    if found is not None:
        raise InvalidTransitionError(f"feedback {feedback_id} already has a candidate")
