"""Search words of an article: what customers call the thing, where the article says it otherwise.

A person sets them (``saf-cli kb words``); an assistant may only suggest them in its answer. They
help to find the article. They are never shown as part of it, so they are no evidence either. The
sync from the helpdesk keeps them.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from saf_storage_sqlite import Database

from ..guardrails.pii_strip import mask
from ..reliability.audit_trail import AuditTrailWriter
from .engine import fts_query, one_form
from .review_queue import (
    CandidateNotFoundError,
    DecisionAuditError,
    ReviewValidationError,
    check_label,
)

MAX_TERMS, MAX_LENGTH = 30, 60


@dataclass(frozen=True)
class ArticleWords:
    chunk_id: str
    title: str
    words: list[str]

    def as_dict(self) -> dict[str, object]:
        return {"chunk_id": self.chunk_id, "title": mask(self.title), "words": self.words}


def split_words(text: str) -> list[str]:
    """``"no sound, cannot log in"``: terms between commas, each once."""
    terms = [" ".join(one_form(part).split()) for part in text.split(",")]
    return list(dict.fromkeys(term for term in terms if term))


def _checked(words: Sequence[str]) -> list[str]:
    if len(words) > MAX_TERMS or any(len(word) > MAX_LENGTH for word in words):
        raise ReviewValidationError(
            f"at most {MAX_TERMS} search words with at most {MAX_LENGTH} characters each"
        )
    if any(mask(word) != word for word in words):
        raise ReviewValidationError("search words must not contain personal data or secrets")
    if idle := [word for word in words if not fts_query(word)]:
        raise ReviewValidationError(
            f"the search skips every word of: {', '.join(idle)}. Add a word that says more"
        )
    return list(words)


class SearchWords:
    def __init__(self, db: Database, audit: AuditTrailWriter | None = None) -> None:
        self._db = db
        self._audit = audit or AuditTrailWriter(db)

    def show(self, tenant_id: str, chunk_id: str | None = None) -> list[ArticleWords]:
        """One article, or every article that has search words."""
        conn = self._db.connect("default")
        try:
            return _read(conn, tenant_id, chunk_id)
        finally:
            conn.close()

    def set(self, tenant_id: str, chunk_id: str, text: str, reviewer: str) -> ArticleWords:
        """Replaces the search words of an article; an empty text removes them."""
        check_label(reviewer, "reviewer")
        words = _checked(split_words(text))
        conn = self._db.connect("default")
        try:
            conn.execute(
                "UPDATE knowledge_chunks SET search_words = ? WHERE tenant_id = ? AND chunk_id = ?",
                (", ".join(words), tenant_id, chunk_id),
            )
            (article,) = _read(conn, tenant_id, chunk_id)
        finally:
            conn.close()
        self._record(tenant_id, article, reviewer)
        return article

    def _record(self, tenant_id: str, article: ArticleWords, reviewer: str) -> None:
        record = {
            "action": "kb_words",
            "kb_ids": [article.chunk_id],
            "approved_by": reviewer,
        }
        try:
            self._audit.append(tenant_id, "kb_words", record)
        except sqlite3.Error as exc:
            raise DecisionAuditError(
                "the search words were saved, but the audit record failed (audit_write_failed)"
            ) from exc


def _read(conn: sqlite3.Connection, tenant_id: str, chunk_id: str | None) -> list[ArticleWords]:
    rows = conn.execute(
        "SELECT chunk_id, title, search_words FROM knowledge_chunks WHERE tenant_id = :tenant "
        "AND (chunk_id = :id OR (:id IS NULL AND search_words <> '')) ORDER BY chunk_id",
        {"tenant": tenant_id, "id": chunk_id},
    ).fetchall()
    if chunk_id is not None and not rows:
        raise CandidateNotFoundError("article not found")
    return [ArticleWords(r[0], r[1], split_words(r[2])) for r in rows]
