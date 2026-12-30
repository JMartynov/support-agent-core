"""Small-corpus No-RAG knowledge engine on SQLite FTS5/BM25 (invariant 4).

The SQL pre-filter (tenant, ACL scope, visibility, ``status='active'``, validity dates, approved
source types) selects the allowed rows *before* the FTS5 MATCH ranks them, so a foreign or stale
article can never be returned. It does not change the order of the others either: the ranking counts
words only in the allowed rows (``_rank``). ``tenant_id`` and ``acl_scopes`` come only from
``AuthContext``.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime
from unicodedata import category, normalize

from saf_adapter_sdk import CanonicalKnowledgeItem
from saf_storage_sqlite import Database, upsert_knowledge_chunk

from ..guardrails.web_form import problem_text, without_labels
from ..models import AuthContext, KnowledgeHit, Visibility
from .article_texts import ArticleTexts
from .held_articles import forget_others, must_wait, suspicious_ids

log = logging.getLogger(__name__)
#: Chunk ids of the curated review queue (``review_queue.py``). The helpdesk sync never
#: writes or deprecates them: they are approved locally, not in the helpdesk.
QUEUE_PREFIX = "kbq-"
_BREAK = re.compile(r"[\W_]")
_PLAIN_WORD = re.compile(r"[a-z0-9]{3,}")
#: In a word: neither a Latin letter, with or without an accent, nor a plain digit.
_FOREIGN = re.compile(r"[^a-z0-9\u00c0-\u024f\u0300-\u036f\u1e00-\u1eff]")
#: Python sorts the marks on one letter in quadratic time, so a long run of them is cut into parts.
_MARKS = re.compile(r"([^\w\s\x00-\x7f]{30})")
_MIN_LETTERS = 3
#: Korean, Chinese and Japanese write a whole syllable or word in one character.
_EAST_ASIAN, _MIN_EAST_ASIAN = "\u2e80", 2
#: For the plain words (a-z, 0-9), and again for the others: a long question in another script
#: must not push out the product name and the error code.
_MAX_TERMS = 32
_STOPWORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "our",
        "you",
        "your",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "not",
        "but",
        "can",
        "cannot",
        "this",
        "that",
        "from",
        "after",
        "before",
        "since",
        "still",
        "same",
        "then",
        "than",
        "into",
        "onto",
        "out",
        "about",
        "please",
        "help",
        "any",
        "all",
        "its",
        "it's",
        "who",
        "what",
        "when",
        "where",
        "which",
        "why",
        "how",
        "does",
        "did",
        "done",
        "get",
        "got",
        "hi",
        "team",
        "thanks",
        "thank",
        "regards",
        "error",
        "fails",
        "failed",
        "failing",
        "fail",
        "issue",
        "problem",
        "working",
        "work",
        "works",
        "stopped",
    ]
)

_ALLOWED_CTE = """
WITH allowed AS (
    SELECT id FROM knowledge_chunks
    WHERE tenant_id = :tenant
      AND status = 'active'
      AND source_type IN ('article', 'template', 'approved_solution')
      AND (effective_from IS NULL OR julianday(effective_from) <= julianday(:ref_time))
      AND (effective_to IS NULL OR CASE WHEN length(effective_to) = 10
            THEN effective_to >= date(:ref_time)
            ELSE julianday(effective_to) >= julianday(:ref_time) END)
      AND (visibility = 'public' OR :visibility = 'internal')
      AND (acl_scope IS NULL OR acl_scope IN (SELECT value FROM json_each(:scopes)))
)
"""
#: An index of the allowed rows only, for one search. Columns and word forms as ``knowledge_fts``.
_OWN_INDEX_SQL = """
CREATE VIRTUAL TABLE temp.own_fts USING fts5(
    title, body, search_words, content='', tokenize='porter unicode61'
)
"""
_FILL_OWN_SQL = (  # constant SQL; every value is a bound parameter
    "INSERT INTO own_fts (rowid, title, body, search_words) "  # noqa: S608
    + _ALLOWED_CTE
    + """
SELECT id, title, body, search_words FROM knowledge_chunks WHERE id IN (SELECT id FROM allowed)
"""
)
_SEARCH_SQL = """
SELECT k.chunk_id, k.title, k.source_type, k.body, k.visibility
FROM own_fts f JOIN knowledge_chunks k ON k.id = f.rowid
WHERE own_fts MATCH :query
ORDER BY bm25(own_fts), k.chunk_id
LIMIT :limit
"""
#: The same pre-filter without a question: how much is there to find at all?
#: Templates come another way than articles, so they would hide a broken import of the articles.
_COUNT_SQL = (  # constant SQL; every value is a bound parameter
    _ALLOWED_CTE  # noqa: S608
    + """
SELECT COUNT(*) FROM knowledge_chunks
WHERE id IN (SELECT id FROM allowed) AND source_type <> 'template'
"""
)
#: The same pre-filter, asked by chunk id (no ranking): which of these may be served at all?
_ADMITTED_SQL = (  # constant SQL; every value is a bound parameter
    _ALLOWED_CTE  # noqa: S608
    + """
SELECT k.chunk_id FROM knowledge_chunks k
WHERE k.id IN (SELECT id FROM allowed) AND k.chunk_id IN (SELECT value FROM json_each(:ids))
"""
)
#: The same pre-filter with the article text, for articles named by id.
_ARTICLES_SQL = (  # constant SQL; every value is a bound parameter
    _ALLOWED_CTE  # noqa: S608
    + """
SELECT k.chunk_id, k.title, k.source_type, k.body, k.visibility FROM knowledge_chunks k
WHERE k.id IN (SELECT id FROM allowed) AND k.chunk_id IN (SELECT value FROM json_each(:ids))
"""
)

_TEXTS_SQL = """
SELECT visibility, title || char(10) || body FROM knowledge_chunks
WHERE tenant_id = :tenant AND status = 'active'
"""


def _hit(row: sqlite3.Row) -> KnowledgeHit:
    return KnowledgeHit(
        kb_id=row[0], title=row[1], source_type=row[2], body=row[3], visibility=row[4]
    )


def one_form(text: str) -> str:
    """Question and article spell an accented letter the same way (NFC): the index does not see
    a composed and a decomposed letter as the same one in every script."""
    return "".join(normalize("NFC", part) for part in _MARKS.split(text))


def _break(char: re.Match[str]) -> str:
    """A mark belongs to its word (Hindi vowel signs); every other such character ends it."""
    return char[0] if category(char[0]).startswith("M") else " "


def _words(text: str) -> Iterator[str]:
    """The words of a text in any script that separates them. A name inside a word with other
    characters ("Windows" with a Korean ending or a raised digit) is a word of its own as well."""
    for word in _BREAK.sub(_break, one_form(text.lower())).split():
        shortest = _MIN_EAST_ASIAN if word[0] >= _EAST_ASIAN else _MIN_LETTERS
        if len(word) >= shortest and any(map(str.isalnum, word)):
            yield word
        if _FOREIGN.search(word):
            yield from _PLAIN_WORD.findall(word)


def fts_query(text: str) -> str:
    """Quote every term so customer text can never use FTS5 query syntax. The number of terms is
    limited, so what a web form says about the problem comes first, then its short values; its
    labels are left out."""
    ordered = f"{problem_text(text)}\n{without_labels(text)}"
    terms = dict.fromkeys(w for w in _words(ordered) if w not in _STOPWORDS)
    plain = [t for t in terms if t.isascii()][:_MAX_TERMS]
    others = [t for t in terms if not t.isascii()][:_MAX_TERMS]
    return " OR ".join(f'"{t}"' for t in plain + others)


def chunk_row(item: CanonicalKnowledgeItem) -> dict[str, object]:
    """The ``knowledge_chunks`` row of a canonical knowledge item."""
    return {
        "chunk_id": item.id,
        "source_type": item.source_type,
        "visibility": item.visibility,
        "acl_scope": item.acl_scope,
        "status": item.status,
        "effective_from": item.effective_from.isoformat() if item.effective_from else None,
        "effective_to": item.effective_to.isoformat() if item.effective_to else None,
        "product_version": item.product_version,
        "language": item.language,
        "approved_by": item.approved_by,
        "source_updated_at": item.source_updated_at.isoformat(),
        "title": one_form(item.title),
        "body": one_form(item.body),
    }


def _utc_iso(value: datetime) -> str:
    """Full UTC timestamp for the validity filter.

    Stored bounds are ISO dates (the DTO type) or full timestamps; SQLite ``julianday`` normalises
    ``+HH:MM`` offsets to UTC. A date-only ``effective_from`` starts at 00:00 UTC; a date-only
    ``effective_to`` covers the whole UTC day. A naive ``ref_time`` is taken as UTC.
    """
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return aware.astimezone(UTC).isoformat()


def _deprecate_missing(conn: sqlite3.Connection, tenant_id: str, synced: list[str]) -> None:
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS saf_synced_chunks (chunk_id TEXT PRIMARY KEY)")
    conn.execute("DELETE FROM saf_synced_chunks")
    conn.executemany("INSERT OR IGNORE INTO saf_synced_chunks VALUES (?)", [(c,) for c in synced])
    conn.execute(
        "UPDATE knowledge_chunks SET status = 'deprecated' WHERE tenant_id = ? "
        "AND status = 'active' AND chunk_id NOT IN (SELECT chunk_id FROM saf_synced_chunks) "
        "AND substr(chunk_id, 1, ?) <> ?",
        (tenant_id, len(QUEUE_PREFIX), QUEUE_PREFIX),
    )


class KnowledgeEngine:
    max_hits = 3

    def __init__(self, db: Database) -> None:
        self._db = db

    def sync(self, tenant_id: str, items: Iterable[CanonicalKnowledgeItem]) -> int:
        """Upsert the helpdesk's knowledge for a tenant; returns how many were written.

        The sync is a full snapshot: in the same transaction, the tenant's active chunks that are
        no longer in it (withdrawn articles) become ``deprecated``, so they are neither found nor
        citable any more. Items whose id uses the review-queue prefix are skipped: a
        helpdesk article can never overwrite, or approve, a curated queue item. An article that
        looks like an instruction to an AI waits for a person, see ``held_articles``.
        """
        items = list(items)
        suspicious = suspicious_ids(items)  # before the transaction: it takes some time
        conn = self._db.connect("default")
        synced: list[str] = []
        waiting: list[str] = []
        try:
            conn.execute("BEGIN IMMEDIATE")
            for item in items:
                if item.id.startswith(QUEUE_PREFIX):
                    log.warning("knowledge sync skipped an item with a reserved id prefix")
                    continue
                row = chunk_row(item)
                if item.id in suspicious and must_wait(conn, tenant_id, row):
                    row["status"] = "draft"
                    waiting.append(item.id)
                upsert_knowledge_chunk(conn, tenant_id, row)
                synced.append(item.id)
            _deprecate_missing(conn, tenant_id, synced)
            forget_others(conn, tenant_id, waiting)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return len(synced)

    def search_verified_knowledge(
        self,
        query: str,
        auth_ctx: AuthContext,
        visibility: Visibility,
        ref_time: datetime,
    ) -> list[KnowledgeHit]:
        match = fts_query(query)
        if not match:
            return []
        params = {
            "tenant": auth_ctx.tenant_id,
            "ref_time": _utc_iso(ref_time),
            "visibility": visibility,
            "scopes": _json_list(auth_ctx.acl_scopes),
            "query": match,
            "limit": self.max_hits,
        }
        conn = self._db.connect("default")
        try:
            rows = _rank(conn, params)
        finally:
            conn.close()
        return [_hit(row) for row in rows]

    def article_texts(self, tenant_id: str) -> ArticleTexts:
        """All active articles of the organisation. Also those that this caller may not read: a
        text can come from a colleague who may."""
        rows = self._rows(_TEXTS_SQL, {"tenant": tenant_id})
        by_kind = {
            kind: tuple(r[1] for r in rows if r[0] == kind) for kind in ("internal", "public")
        }
        return ArticleTexts(**by_kind)

    def count_readable(
        self, auth_ctx: AuthContext, visibility: Visibility, ref_time: datetime
    ) -> int:
        """How many articles, without templates, a search of this caller looks through."""
        params = {
            "tenant": auth_ctx.tenant_id,
            "ref_time": _utc_iso(ref_time),
            "visibility": visibility,
            "scopes": _json_list(auth_ctx.acl_scopes),
        }
        return int(self._rows(_COUNT_SQL, params)[0][0])

    def admitted_ids(
        self,
        chunk_ids: Iterable[str],
        auth_ctx: AuthContext,
        visibility: Visibility,
        ref_time: datetime,
    ) -> set[str]:
        """The ids among ``chunk_ids`` that pass the search pre-filter (tenant, status, source
        type, validity, visibility, ACL), independent of any query or ranking."""
        rows = self._rows(_ADMITTED_SQL, _by_id(chunk_ids, auth_ctx, visibility, ref_time))
        return {str(r[0]) for r in rows}

    def admitted_articles(
        self,
        chunk_ids: Iterable[str],
        auth_ctx: AuthContext,
        visibility: Visibility,
        ref_time: datetime,
    ) -> list[KnowledgeHit]:
        """``admitted_ids`` with title and body."""
        rows = self._rows(_ARTICLES_SQL, _by_id(chunk_ids, auth_ctx, visibility, ref_time))
        return [_hit(row) for row in rows]

    def _rows(self, sql: str, params: Mapping[str, object]) -> list[sqlite3.Row]:
        conn = self._db.connect("default")
        try:
            return list(conn.execute(sql, params))
        finally:
            conn.close()


def _rank(conn: sqlite3.Connection, params: Mapping[str, object]) -> list[sqlite3.Row]:
    """The best allowed rows. BM25 weighs a word by how many articles have it, and FTS5 counts all
    articles of its index. In ``knowledge_fts`` these are also articles of other organisations and
    teams, and withdrawn ones, so the allowed rows get an index of their own (about 0.1 s for
    1,000 articles of 300 words). It is in memory and ends with the connection."""
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("BEGIN")  # both statements see the same articles; closing the connection ends it
    conn.execute(_OWN_INDEX_SQL)
    conn.execute(_FILL_OWN_SQL, params)
    return conn.execute(_SEARCH_SQL, params).fetchall()


def _by_id(
    chunk_ids: Iterable[str], auth_ctx: AuthContext, visibility: Visibility, ref_time: datetime
) -> dict[str, object]:
    """Parameters of the queries that take article ids."""
    return {
        "tenant": auth_ctx.tenant_id,
        "ref_time": _utc_iso(ref_time),
        "visibility": visibility,
        "scopes": _json_list(auth_ctx.acl_scopes),
        "ids": _json_list(chunk_ids),
    }


def _json_list(values: Iterable[str]) -> str:
    return json.dumps(list(values))
