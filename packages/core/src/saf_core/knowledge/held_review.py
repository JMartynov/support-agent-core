"""A person looks at an article that the sync held back (``held_articles``)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING

from saf_storage_sqlite import Database

from ..reliability.audit_trail import AuditTrailWriter
from ..replies.models import ReplyRefused
from .review_queue import CandidateNotFoundError, DecisionAuditError

if TYPE_CHECKING:
    from ..replies.approvers import PersonApprover


@dataclass(frozen=True)
class HeldArticle:
    chunk_id: str
    since: str
    visibility: str
    acl_scope: str | None
    title: str
    body: str
    source_hash: str

    def as_dict(self) -> dict[str, object]:
        """For the list: no text, which could be shown to an AI."""
        return {"chunk_id": self.chunk_id, "since": self.since, "visibility": self.visibility}


_HELD = """
SELECT h.chunk_id, h.since, k.visibility, k.acl_scope, k.title, k.body, h.source_hash
FROM held_articles h JOIN knowledge_chunks k
  ON k.tenant_id = h.tenant_id AND k.chunk_id = h.chunk_id
WHERE h.tenant_id = ? AND h.state = 'held' AND h.source_hash = k.source_hash
ORDER BY h.since, h.chunk_id
"""


class HeldArticles:
    def __init__(self, db: Database) -> None:
        self._db = db

    def waiting(self, tenant_id: str) -> list[HeldArticle]:
        conn = self._db.connect("default")
        try:
            return [HeldArticle(*row) for row in conn.execute(_HELD, (tenant_id,))]
        finally:
            conn.close()

    def one(self, tenant_id: str, chunk_id: str) -> HeldArticle:
        found = [a for a in self.waiting(tenant_id) if a.chunk_id == chunk_id]
        if not found:
            raise CandidateNotFoundError("no such article waits, see kb held")
        return found[0]

    def clear(self, tenant_id: str, article: HeldArticle, person: PersonApprover) -> None:
        """Only the text that the person saw, for the readers that they saw."""
        if not self._cleared(tenant_id, article, person.approver_id):
            raise ReplyRefused("article_changed")
        proof = [f"approver:{person.approver_id}", f"approver_key:{person.fingerprint}"]
        record = {"action": "kb_clear", "kb_ids": [article.chunk_id], "reasons": proof}
        try:
            AuditTrailWriter(self._db).append(tenant_id, "kb_clear", record)
        except sqlite3.Error as exc:
            raise DecisionAuditError(
                "the article was cleared, but the audit record failed (audit_write_failed)"
            ) from exc

    def _cleared(self, tenant_id: str, article: HeldArticle, person: str) -> bool:
        conn = self._db.connect("default")
        try:
            conn.execute("BEGIN IMMEDIATE")
            seen = (article.source_hash, article.visibility, article.acl_scope)
            same = (tenant_id, article.chunk_id, *seen)
            done = conn.execute(
                "UPDATE held_articles SET state = 'cleared', decided_by = ? WHERE tenant_id = ? "
                "AND chunk_id = ? AND source_hash = ? AND visibility = ? AND acl_scope IS ? "
                "AND state = 'held'",
                (person, *same),
            ).rowcount
            shown = conn.execute(
                "UPDATE knowledge_chunks SET status = 'active' WHERE tenant_id = ? "
                "AND chunk_id = ? AND source_hash = ? AND visibility = ? AND acl_scope IS ? "
                "AND status = 'draft'",
                same,
            ).rowcount
            is_done = done == 1 and shown == 1
            conn.execute("COMMIT" if is_done else "ROLLBACK")
            return is_done
        finally:
            conn.close()
