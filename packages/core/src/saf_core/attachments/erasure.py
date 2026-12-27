"""Attachments of one person, for ``saf-cli gdpr delete-subject`` (H-13).

Files are stored per ticket. Only the memory rows connect a person with tickets, so files can be
left that this command cannot assign to anybody; it says so.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .store import AttachmentStore

FILES_LEFT = (
    "attachment files of other or unknown tickets remain; this command cannot tell whether some "
    "belong to this person. Delete all with: saf-mcp-server --config <saf.yaml> "
    "--delete-attachments"
)


def tickets_of(conn: sqlite3.Connection, tenant_id: str, subject_ref: str) -> list[str]:
    """Read it before the rows are erased."""
    who = (tenant_id, subject_ref)
    rows = conn.execute(
        "SELECT ticket_id FROM message_dag WHERE tenant_id = ? AND subject_ref = ? "
        "UNION SELECT ticket_id FROM case_summaries WHERE tenant_id = ? AND subject_ref = ?",
        (*who, *who),
    )
    return [str(row[0]) for row in rows.fetchall() if row[0]]


@dataclass(frozen=True)
class Erasure:
    files: int  # of the person's known tickets
    failed: int = 0  # still there after a deletion
    others: int = 0  # files of other tickets


def erase(root: Path, tenant_id: str, tickets: Sequence[str], *, confirm: bool) -> Erasure:
    """Only counts unless ``confirm``."""
    store = AttachmentStore(root)
    every = store.count_all()
    found = sum(store.count(tenant_id, ticket) for ticket in tickets)
    if confirm:
        for ticket in tickets:
            store.delete_ticket(tenant_id, ticket)
    failed = sum(store.count(tenant_id, ticket) for ticket in tickets) if confirm else 0
    return Erasure(found, failed, every - found)
