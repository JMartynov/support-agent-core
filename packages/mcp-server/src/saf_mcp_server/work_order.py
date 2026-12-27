"""The order of the work list and the reason for each place (H-20). Fixed rules, no model.

1. The customer does not wait for us (our answer is the last word): always at the end.
2. Otherwise: overdue, then longer than our own limit, then waiting, then not known.
3. In each group: higher priority first, then the longer wait, then the longest unchanged.

What is not known is named as such. It is never read as 0 or as "in time".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum

from saf_core.guardrails.unanswered import State

#: The usual names. Another name is shown, but its rank is not known.
PRIORITIES = {
    "emergency": 0,
    "urgent": 0,
    "critical": 0,
    "high": 1,
    "medium": 2,
    "normal": 2,
    "low": 3,
}
#: Neither hidden at the end nor pushed to the front.
UNKNOWN_PRIORITY = 2


class Group(IntEnum):
    OVERDUE = 0
    OVER_LIMIT = 1
    WAITING = 2
    NOT_KNOWN = 3
    CUSTOMER_IS_NEXT = 4


@dataclass(frozen=True)
class Facts:
    ticket_id: str
    updated_at: datetime
    #: Marked by the helpdesk, or its due time has passed.
    is_overdue: bool
    #: Is the customer's last message answered?
    last_message: State
    waiting_min: int | None
    #: As the helpdesk names it.
    priority: str | None


def rank(priority: str | None) -> int | None:
    return PRIORITIES.get((priority or "").strip().casefold())


def rank_or_middle(priority: str | None) -> int:
    known = rank(priority)
    return UNKNOWN_PRIORITY if known is None else known


def _over(facts: Facts, limit: int | None) -> bool:
    return limit is not None and facts.waiting_min is not None and facts.waiting_min > limit


def group(facts: Facts, limit: int | None) -> Group:
    if facts.last_message == "answered":
        return Group.CUSTOMER_IS_NEXT
    if facts.is_overdue:
        return Group.OVERDUE
    if _over(facts, limit):
        return Group.OVER_LIMIT
    return Group.WAITING if facts.last_message == "unanswered" else Group.NOT_KNOWN


def _waiting(facts: Facts, limit: int | None) -> str:
    if facts.last_message == "answered":
        return "Our answer is the last word; the customer is next."
    if facts.last_message == "unknown" or facts.waiting_min is None:
        return "It is not known whether or how long the customer waits."
    text = f"The customer has waited at least {facts.waiting_min} minutes"
    return f"{text}, more than our limit of {limit}." if _over(facts, limit) else f"{text}."


def _priority(priority: str | None) -> str:
    if priority is None:
        return "The priority is not known."
    if rank(priority) is None:
        return f"Priority {priority}: its rank is not known, it counts as normal."
    return f"Priority {priority}."


def reason(facts: Facts, limit: int | None) -> str:
    parts = [_waiting(facts, limit), _priority(facts.priority)]
    return " ".join(["Overdue.", *parts] if facts.is_overdue else parts)


def in_order(tickets: list[Facts], limit: int | None) -> list[Facts]:
    def place(facts: Facts) -> tuple[int, int, int, datetime, str]:
        waited = -1 if facts.waiting_min is None else facts.waiting_min
        return (
            group(facts, limit),
            rank_or_middle(facts.priority),
            -waited,
            facts.updated_at,
            facts.ticket_id,
        )

    return sorted(tickets, key=place)
