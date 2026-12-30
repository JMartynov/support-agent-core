"""What the audit trail knows about the approvers' rights.

Every change is recorded before the approver file is saved. If the save fails, a second record says
so and takes the first one back. A record names the fingerprint of the entry's key, because the same
staff id can stand in several approver files.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from saf_storage_sqlite import init_db
from saf_storage_sqlite.errors import NewerDatabaseError, UnsafeFilesystemError

from ..reliability.audit_trail import AuditTrailWriter
from .approvers import RightsChange
from .models import ReplyRefused

NOT_AVAILABLE = "audit_trail_not_available"
NOT_FOUND = "audit_trail_not_found"
_NOT_STORED = "approver_change_not_stored"
_RENEWAL = "approver_key_renewal"
_GIVES_RIGHTS = ("approver_registration", "approver_rights_change", "approver_rights_confirmed")
_RECORDS = """
SELECT decision_json FROM audit_trail_decisions
WHERE json_extract(decision_json, '$.reasons[0]') = ?
  AND json_extract(decision_json, '$.action') LIKE 'approver_%'
"""


@contextmanager
def _available() -> Iterator[None]:
    try:
        yield
    except (sqlite3.Error, OSError, NewerDatabaseError, UnsafeFilesystemError):
        raise ReplyRefused(NOT_AVAILABLE) from None


@dataclass(frozen=True)
class ApproverHistory:
    database: Path
    tenant_id: str
    decision_type: str  # of the audit records

    def note(self, change: RightsChange) -> None:
        reasons = [
            f"approver:{change.approver_id}",
            f"key:{change.key}",
            *([f"may:{right}" for right in sorted(change.may)] or ["may:nothing"]),
            *(f"before:{right}" for right in sorted(change.before)),
        ]
        action = change.action
        if not change.stored:
            action, reasons = _NOT_STORED, [*reasons[:2], f"action:{change.action}"]
        self._append(action, reasons, change.by)

    def note_renewal(self, approver_id: str, old: str, new: str) -> None:
        reasons = [f"approver:{approver_id}", f"key_before:{old}", f"key_after:{new}"]
        self._append(_RENEWAL, reasons, approver_id)

    def _append(self, action: str, reasons: list[str], by: str) -> None:
        record = {"action": action, "reasons": reasons, "approved_by": by}
        with _available():
            AuditTrailWriter(init_db(self.database)).append(
                self.tenant_id, self.decision_type, record
            )

    def had_rights(self, approver_id: str, key: str) -> bool:
        """Whether this entry had rights, also under its key before or after a renewal. Of every
        tenant: they can share the approver file. Whoever registered with the command left a
        record in the database, so a missing one is a wrong setting: it is not created here."""
        if not self.database.is_file():
            raise ReplyRefused(NOT_FOUND)
        with _available(), closing(init_db(self.database).connect()) as conn:
            rows = conn.execute(_RECORDS, (f"approver:{approver_id}",)).fetchall()
        records = [json.loads(row[0]) for row in rows]
        given = _times_given(records)
        return any(given[name] > 0 for name in _same_entry(records, key))


def _labels(record: dict[str, Any]) -> dict[str, str]:
    """The reasons as name and value; of ``may`` and ``before`` only the last, unused here."""
    parts = [str(reason).partition(":") for reason in record["reasons"]]
    return {name: value for name, _, value in parts}


def _times_given(records: list[dict[str, Any]]) -> Counter[str]:
    """Per key: how many stored changes gave rights. One that was not stored takes back only
    itself, never an earlier one."""
    given: Counter[str] = Counter()
    for record in records:
        labels = _labels(record)
        if "key" not in labels:  # a version without rights wrote it
            continue
        if record["action"] in _GIVES_RIGHTS:
            given[labels["key"]] += 1
        elif record["action"] == _NOT_STORED and labels["action"] in _GIVES_RIGHTS:
            given[labels["key"]] -= 1
    return given


def _same_entry(records: list[dict[str, Any]], key: str) -> set[str]:
    """This key and those it was renewed from or to."""
    renewals = [_labels(record) for record in records if record["action"] == _RENEWAL]
    pairs = [{labels["key_before"], labels["key_after"]} for labels in renewals]
    keys = {key}
    while more := [pair for pair in pairs if pair & keys and not pair <= keys]:
        keys.update(*more)
    return keys
