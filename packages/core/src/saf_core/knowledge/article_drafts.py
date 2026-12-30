"""The way into the review queue: a colleague's correction becomes a draft article.

This module only stores drafts. It cannot approve one: that needs a person with a passphrase
(``approval_cli``), because a correction can be wrong or hold a hidden instruction. A draft is
always internal, and the search does not find it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError
from saf_adapter_sdk import AdapterConfigError
from saf_storage_sqlite import Database

from ..config import SafConfig
from ..replies.config import load_replies_config
from .engine import QUEUE_PREFIX
from .review_queue import (
    Feedback,
    KbCandidate,
    Proposal,
    ReviewQueue,
    check_proposal,
    text_hash,
)

SECTION = "article_drafts"
ACTION = "corrected_in_chat"


class ArticleDraftsConfig(BaseModel):
    """The section ``article_drafts`` of ``saf.yaml``. Missing or ``enabled: false``: Claude cannot
    propose articles. ``saf-cli kb`` works all the same, for the drafts that exist."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: StrictBool = False
    #: Default: the file of ``customer_replies``, so the approvers are the same people.
    approver_file: Path | None = None


def load_article_drafts_config(config: SafConfig) -> ArticleDraftsConfig:
    """``approver_file`` is always set in the result."""
    raw = (config.model_extra or {}).get(SECTION)
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise AdapterConfigError(f"{SECTION} must be a mapping")
    try:
        section = ArticleDraftsConfig.model_validate(dict(raw))
    except ValidationError as exc:
        names = sorted({".".join(map(str, e["loc"])) for e in exc.errors()})
        raise AdapterConfigError(f"invalid {SECTION}: {', '.join(names)}") from None
    own = section.approver_file
    file = load_replies_config(config).approver_file if own is None else own
    # An absolute path on the right of "/" wins.
    return section.model_copy(update={"approver_file": config.base_dir / file})


@dataclass(frozen=True)
class DraftSource:
    """Where a correction comes from. ``subject_ref``: the ticket's customer, so that an erasure
    request finds the draft and the article made from it."""

    tenant_id: str
    ticket_id: str
    subject_ref: str
    run_id: str | None = None


@dataclass(frozen=True)
class Article:
    """Checked and masked: exactly what would be stored."""

    title: str
    body: str
    acl_scope: str
    language: str = "en"

    def proposal(self) -> Proposal:
        return Proposal(self.title, self.body, self.acl_scope, self.language)


class ArticleDrafts:
    """Stores drafts, and nothing else."""

    def __init__(
        self, db: Database, *, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._db = db
        self._queue = ReviewQueue(db, clock=clock)

    def checked(self, title: str, body: str, acl_scope: str, language: str = "en") -> Article:
        """``ReviewValidationError``: this can be no article. Stores nothing."""
        article = Article(title, body, acl_scope, language)
        return Article(*check_proposal(article.proposal()), acl_scope, language)

    def store(self, source: DraftSource, article: Article) -> tuple[KbCandidate, bool]:
        """The draft, and whether the same one was there before."""
        same = self._same(source, article)
        if same is not None:
            return self._queue.get(source.tenant_id, same), True
        feedback = Feedback(
            ACTION,
            {"ticket_id": source.ticket_id, "title": article.title},
            run_id=source.run_id,
            subject_ref=source.subject_ref,
        )
        number = self._queue.record_feedback(source.tenant_id, feedback)
        return self._queue.propose(source.tenant_id, number, article.proposal()), False

    def _same(self, source: DraftSource, article: Article) -> str | None:
        conn = self._db.connect("default")
        try:
            row = conn.execute(
                "SELECT chunk_id FROM knowledge_chunks WHERE tenant_id = ? AND subject_ref = ? "
                "AND source_hash = ? AND acl_scope = ? AND status IN ('draft', 'active') "
                "AND substr(chunk_id, 1, ?) = ?",
                (
                    source.tenant_id,
                    source.subject_ref,
                    text_hash(article.title, article.body),
                    article.acl_scope,
                    len(QUEUE_PREFIX),
                    QUEUE_PREFIX,
                ),
            ).fetchone()
        finally:
            conn.close()
        return None if row is None else str(row["chunk_id"])
