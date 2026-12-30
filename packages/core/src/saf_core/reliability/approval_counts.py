"""How persons decided, for ``saf-cli health``: totals of the whole installation, never of a person.

Below ``MIN_APPROVALS`` there is no number at all [proposed]. The numbers are a hint, never a
problem: a quick approval of a short text can be right. Approvals of a test script do not count.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from collections.abc import Callable
from statistics import median

TOO_FEW = "too few"
MIN_APPROVALS = 5
QUICK_SECONDS = 10  # [proposed]

#: Older records of pictures have no ``mode``; the name of the script tells it there.
_DECISIONS = """
SELECT decision_type AS kind, json_extract(decision_json, '$.action') AS action,
       json_extract(decision_json, '$.reasons[0]') AS reason,
       json_extract(decision_json, '$.decision_seconds') AS seconds
FROM audit_trail_decisions
WHERE tenant_id = :tenant AND created_at >= :since
  AND decision_type IN ('customer_reply', 'ticket_change', 'picture_release')
  AND json_extract(decision_json, '$.mode') IS NOT 'scripted_test'
  AND json_extract(decision_json, '$.approved_by') IS NOT 'scripted-test-approver'
"""
#: A reason with these beginnings comes from a person: ``reject`` and ``cancel``.
_BY_A_PERSON = ("rejected:", "cancelled_by_person")
#: Name in the answer: decision type and approval, then what else is counted.
_KINDS = {
    "replies": ("customer_reply", "reply_approved"),
    "ticket_changes": ("ticket_change", "change_approved"),
    "pictures": ("picture_release", "released"),
}
_CANCELLED: dict[str, tuple[str, ...]] = {
    "refused_by_a_person": ("reply_cancelled", "change_cancelled")
}
_MORE: dict[str, dict[str, tuple[str, ...]]] = {
    "replies": _CANCELLED
    | {"replaced_texts": ("reply_replaced",), "refused_by_the_rules": ("reply_refused",)},
    "ticket_changes": _CANCELLED,
    "pictures": {},
}


def _times(approvals: list[sqlite3.Row]) -> object:
    """Approvals of an earlier version have no time. The others are rounded up when stored, so
    10.9 seconds are not "up to 10"."""
    seconds = [row["seconds"] for row in approvals if row["seconds"] is not None]
    if len(seconds) < MIN_APPROVALS:
        return TOO_FEW
    quick = sum(value <= QUICK_SECONDS for value in seconds)
    return {"median": median(seconds), f"up_to_{QUICK_SECONDS}_seconds": quick, "of": len(seconds)}


def _is_counted(row: sqlite3.Row) -> bool:
    """A draft can also end because somebody wrote or the ticket changed; nobody refused it."""
    ended = str(row["action"]).endswith("_cancelled")
    return not ended or str(row["reason"]).startswith(_BY_A_PERSON)


def _of_kind(name: str, rows: list[sqlite3.Row]) -> object:
    kind, approval = _KINDS[name]
    mine = [row for row in rows if row["kind"] == kind and _is_counted(row)]
    count = Counter(row["action"] for row in mine)
    if count[approval] < MIN_APPROVALS:
        return TOO_FEW
    more = {label: sum(count[a] for a in actions) for label, actions in _MORE[name].items()}
    times = _times([row for row in mine if row["action"] == approval])
    return {"approved": count[approval], **more, "seconds_to_decide": times}


def count_approvals(rows: Callable[[str], list[sqlite3.Row]]) -> dict[str, object]:
    """``rows`` runs a query for one tenant and the window of ``health``."""
    found = rows(_DECISIONS)
    return {name: _of_kind(name, found) for name in _KINDS}
