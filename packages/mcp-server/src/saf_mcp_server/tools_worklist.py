"""What should I take next? ``find_tickets`` with sort ``next``: open tickets in order, each with a
reason.

One search finds open tickets, then the first ones are read, because only the messages tell whether
a customer waits. The order is in ``work_order``. Read-only; same access rules as the search.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime

from mcp.server.mcpserver.exceptions import ToolError
from saf_adapter_sdk import (
    MAX_OUTPUT_TOKENS,
    CanonicalTicketBundle,
    TicketListItem,
    TicketPage,
)
from saf_adapter_sdk.search import MAX_SEARCH_LIMIT
from saf_core.guardrails.unanswered import unanswered

from .models import WorkItem, WorkList
from .service import McpBackend, tool_error
from .staff_activity import owner
from .tools_read import cut, tokens
from .tools_search import (
    LAG,
    SUBJECT_CHARS,
    Asked,
    Paging,
    _bundle,
    _failures_recorded,
    _name,
    _open,
    _page,
    _query,
    _record,
    _Session,
    _suspicious,
    _texts,
    _wrapped,
    about_test_list,
)
from .work_order import Facts, in_order, rank_or_middle, reason

FLAG = "sort_next"
#: Each ticket is a separate read from the helpdesk.
MAX_READ = 20
SUBJECT_SIZES = (SUBJECT_CHARS, 80, 40, 20)


def _priority_name(session: _Session, ref: str | None) -> str | None:
    if ref is None:
        return None
    return _name(next((p.name for p in session.directory.priorities if p.ref == ref), ref))


def _chosen(session: _Session, page: TicketPage) -> list[TicketListItem]:
    """Which of the listed tickets are read: higher priority first, then the longest unchanged."""

    def place(item: TicketListItem) -> tuple[int, datetime]:
        priority = _priority_name(session, item.priority_ref)
        return rank_or_middle(priority), item.updated_at

    return sorted(page.items, key=place)[:MAX_READ]


def _facts(session: _Session, bundle: CanonicalTicketBundle) -> Facts:
    now = session.backend.now()
    waits = unanswered(bundle, now)
    minutes = None if waits.since is None else int((now - waits.since).total_seconds() // 60)
    return Facts(
        ticket_id=bundle.ticket_id,
        updated_at=bundle.updated_at,
        is_overdue=bundle.is_overdue or (bundle.due_at is not None and bundle.due_at <= now),
        last_message=waits.state,
        waiting_min=minutes,
        priority=_priority_name(session, bundle.priority_ref),
    )


def _is_listed(session: _Session, bundle: CanonicalTicketBundle) -> bool:
    in_test = session.backend.in_test_list(bundle.ticket_id)
    return in_test and session.visible(bundle) and bundle.state in (None, "open")


async def _read(
    session: _Session, items: list[TicketListItem]
) -> tuple[dict[str, CanonicalTicketBundle], int]:
    """The tickets, and how many could not be read. Without tickets that are closed, hidden or
    gone meanwhile: the index can lag. One failure does not stop the others."""
    ids = [item.ticket_id for item in items]
    # The backend's own limits decide how many run at the same time.
    answers = await asyncio.gather(
        *(_bundle(session.backend, i) for i in ids), return_exceptions=True
    )
    failures = [a for a in answers if isinstance(a, BaseException)]
    for failure in failures:
        if not isinstance(failure, ToolError) or len(failures) == len(ids):
            raise failure  # a defect of ours, or nothing at all could be read
    # By the id of the answer: after a merge the helpdesk may answer with the other ticket.
    read = {
        bundle.ticket_id: bundle
        for bundle in answers
        if isinstance(bundle, CanonicalTicketBundle) and _is_listed(session, bundle)
    }
    return read, len(failures)


#: Read and compared, and failed to read.
_Counts = tuple[int, int]
#: Seen in the live demo: "no ticket has a priority set".
PRIORITY_NOT_KNOWN = (
    "Where the priority is null, say that it is not known; do not say that no priority is set."
)


def _row(session: _Session, place: int, facts: Facts, bundle: CanonicalTicketBundle) -> WorkItem:
    item = TicketListItem.of(bundle)
    return WorkItem(
        place=place,
        ticket_id=facts.ticket_id,
        number=bundle.number,
        subject=cut(_texts(item)[0], SUBJECT_CHARS),
        status=session.status_name(bundle.status_ref),
        priority=facts.priority,
        owner=owner(bundle, session.backend.auth.staff_ref),
        is_overdue=facts.is_overdue,
        last_customer_message=facts.last_message,
        waiting_min=facts.waiting_min,
        is_legal_or_billing_hold=bundle.is_legal_or_billing_hold,
        reason=reason(facts, session.desk.waiting_limit_min),
        prompt_injection_suspected=_suspicious(item),
    )


def _note(session: _Session, page: TicketPage, rows: list[WorkItem], counts: _Counts) -> str:
    examined, failed = counts
    total = "an unknown number of" if page.total is None else str(page.total)
    parts = [f"{examined} of {total} open tickets were examined."]
    parts += about_test_list(session.backend)
    if failed:
        parts.append(f"{failed} could not be read and are missing here.")
    if page.next_cursor is not None or examined < len(page.items):
        parts.append("Others were not, and one of them can be more urgent.")
    if session.desk.waiting_limit_min is None:
        parts.append("No own waiting limit is configured.")
    if any(row.priority is None for row in rows):
        parts.append(PRIORITY_NOT_KNOWN)
    return " ".join([*parts, LAG] if page.may_lag else parts)


def _fitting(result: WorkList) -> WorkList:
    for size in SUBJECT_SIZES:
        rows = [t.model_copy(update={"subject": _wrapped(t.subject, size)}) for t in result.tickets]
        fitted = result.model_copy(update={"tickets": rows})
        if tokens(fitted) <= MAX_OUTPUT_TOKENS:
            return fitted
    raise tool_error("RESULT_TOO_LARGE", "ask again with a smaller limit")


async def work_list(backend: McpBackend, asked: Asked, limit: int) -> WorkList:
    if asked.state not in (None, "open"):
        raise tool_error("INVALID_FILTER", "sort next is for open tickets only: leave state out")
    flags = [*asked.names(), FLAG]
    async with _failures_recorded(backend, "find_tickets", flags):
        result = await _work_list(backend, replace(asked, state="open"), limit)
        _record(backend, "find_tickets", flags, result_count=len(result.tickets))
        return result


async def _work_list(backend: McpBackend, asked: Asked, limit: int) -> WorkList:
    session = await _open(backend)
    page = await _page(session, _query(session, asked, Paging("updated_asc", MAX_SEARCH_LIMIT)))
    read, failed = await _read(session, _chosen(session, page))
    facts = [_facts(session, bundle) for bundle in read.values()]
    ordered = in_order(facts, session.desk.waiting_limit_min)
    rows = [_row(session, n, f, read[f.ticket_id]) for n, f in enumerate(ordered[:limit], 1)]
    return _fitting(
        WorkList(
            tickets=rows,
            examined=len(ordered),
            total_open=page.total,
            waiting_limit_min=session.desk.waiting_limit_min,
            note=_note(session, page, rows, (len(ordered), failed)),
        )
    )
