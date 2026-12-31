"""Articles from the helpdesk that look like an instruction to an AI.

Everybody who may write an article in the helpdesk could otherwise put a sentence in front of the
model. The sync takes such an article over as a draft, so no search finds it, until an approver has
read it (``saf-cli kb clear``, see ``held_review``). The decision counts for this text and for
those who could read it then: after a change of either the article waits again.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections import OrderedDict
from collections.abc import Iterable
from datetime import UTC, datetime

from saf_adapter_sdk import CanonicalKnowledgeItem

from ..guardrails.prompt_boundary import detect_prompt_injection

#: A text costs some milliseconds, and each sync brings all articles again.
_KNOWN: OrderedDict[str, bool] = OrderedDict()
_MOST_KNOWN = 20_000


def text_hash(title: str, body: str) -> str:
    """As ``knowledge_chunks.source_hash``."""
    return hashlib.sha256(f"{title}\n{body}".encode()).hexdigest()


def is_suspicious(title: str, body: str) -> bool:
    key = text_hash(title, body)
    if key not in _KNOWN:
        _KNOWN[key] = detect_prompt_injection(f"{title}\n{body}")
        if len(_KNOWN) > _MOST_KNOWN:
            _KNOWN.popitem(last=False)
    return _KNOWN[key]


def suspicious_ids(items: Iterable[CanonicalKnowledgeItem]) -> set[str]:
    return {i.id for i in items if i.status == "active" and is_suspicious(i.title, i.body)}


def must_wait(conn: sqlite3.Connection, tenant_id: str, row: dict[str, object]) -> bool:
    """Inside the sync's transaction. ``False``: a person has cleared exactly this text for these
    readers."""
    found = text_hash(str(row["title"]), str(row["body"]))
    readers = (row["visibility"], row["acl_scope"])
    cleared = conn.execute(
        "SELECT 1 FROM held_articles WHERE tenant_id = ? AND chunk_id = ? AND source_hash = ? "
        "AND visibility = ? AND acl_scope IS ? AND state = 'cleared'",
        (tenant_id, row["chunk_id"], found, *readers),
    ).fetchone()
    if cleared is not None:
        return False
    conn.execute(
        "INSERT INTO held_articles (tenant_id, chunk_id, source_hash, visibility, acl_scope, "
        "state, since) VALUES (?, ?, ?, ?, ?, 'held', ?) ON CONFLICT (tenant_id, chunk_id) "
        "DO UPDATE SET source_hash = excluded.source_hash, visibility = excluded.visibility, "
        "acl_scope = excluded.acl_scope, state = 'held', since = excluded.since, "
        "decided_by = NULL WHERE source_hash <> excluded.source_hash OR state <> 'held' "
        "OR visibility <> excluded.visibility OR acl_scope IS NOT excluded.acl_scope",
        (tenant_id, row["chunk_id"], found, *readers, datetime.now(UTC).isoformat()),
    )
    return True


def forget_others(conn: sqlite3.Connection, tenant_id: str, waiting: Iterable[str]) -> None:
    """An article that is gone or was corrected in the helpdesk waits for nobody."""
    keep = set(waiting)
    rows = conn.execute(
        "SELECT chunk_id FROM held_articles WHERE tenant_id = ? AND state = 'held'", (tenant_id,)
    ).fetchall()
    gone = [(tenant_id, r[0]) for r in rows if r[0] not in keep]
    conn.executemany("DELETE FROM held_articles WHERE tenant_id = ? AND chunk_id = ?", gone)
