"""Finding, listing and counting tickets. Read-only.

The access scopes come from the configuration, go into every query, and are checked again for every
ticket. Nothing in an answer says that a ticket outside them exists. Search results are no evidence
for the Grounding Verifier: a note or reply must be based on the opened ticket.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections import OrderedDict, deque
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import TypeVar

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import ValidationError
from saf_adapter_sdk import (
    MAX_EXCERPT,
    MAX_OUTPUT_TOKENS,
    AdapterCapabilities,
    CanonicalDirectory,
    CanonicalTicketBundle,
    CapabilityNotSupportedError,
    DirectoryItem,
    NotFoundError,
    TicketFinder,
    TicketListItem,
    TicketPage,
    TicketQuery,
    TicketSearch,
    ValidationAdapterError,
    is_visible,
    last_contact,
)
from saf_adapter_sdk.search import MAX_SEARCH_LIMIT
from saf_core.dedup.engine import SUBJECT
from saf_core.guardrails.cut_text import read_cut, read_excerpt
from saf_core.guardrails.decoding import rule_text
from saf_core.guardrails.prompt_boundary import detect_prompt_injection, wrap_untrusted
from saf_core.reliability import AuditTrailWriter

from .auth import TicketSearchSection
from .models import StatusTotal, TicketCounts, TicketList, TicketRow
from .service import McpBackend, clean_text, tool_error
from .tools_read import cut, tokens

log = logging.getLogger(__name__)
UNTRUSTED_TICKET_TAG = "untrusted_ticket_text"
MAX_ROWS = 10
MAX_CURSORS = 100
MAX_NAMES = 40
SUBJECT_CHARS, EXCERPT_CHARS, NAME_CHARS = 200, 200, 60
#: Subject and excerpt lengths, tried in order until the answer fits.
SIZES = ((SUBJECT_CHARS, EXCERPT_CHARS), (120, 80), (80, 0), (40, 0), (20, 0))
UNREADABLE = "[this text could not be read; open the ticket in the helpdesk]"
REFUSED = (
    "the helpdesk refused this search; try a few longer and rarer words. "
    "If that does not help, check the connection to the helpdesk"
)
LAG = "Very recent changes can be missing."
LAST_CONTACT = (
    '"Updated" is the last message from or to the customer, not any change of the ticket.'
)
_ID = re.compile(r"#?([A-Za-z0-9_.:-]{1,128})")
COUNT_REFUSED = (
    "this server is set up for a test and cannot count, because the helpdesk would count other "
    "tickets too. List the tickets instead"
)
#: The same words always: a hint that something was left out could be used to look for it.
TEST_LIST = (
    "This server is set up for a test: only tickets of the test are listed, and some of them can "
    "be missing."
)
#: Requests for one search while a test list is set.
TEST_PAGES = 10
T = TypeVar("T")
DateRange = tuple[date | None, date | None]


@dataclass(frozen=True)
class Asked:
    """The filters as the client gave them."""

    text: str | None = None
    status: Sequence[str] = ()
    state: str | None = None
    assigned_to: str | None = None
    mine: bool = False
    unassigned: bool = False
    created: DateRange = (None, None)
    updated: DateRange = (None, None)

    def names(self) -> list[str]:
        """Which filters were used, for the audit trail: never their values."""
        used = {
            "text": self.text,
            "status": self.status,
            "state": self.state,
            "assigned_to": self.assigned_to,
            "mine": self.mine,
            "unassigned": self.unassigned,
            "created": any(self.created),
            "updated": any(self.updated),
        }
        return [name for name, value in used.items() if value]


@dataclass(frozen=True)
class Paging:
    sort: str = "updated_desc"
    limit: int = MAX_ROWS
    cursor: str | None = None


@dataclass
class SearchDesk:
    """The limit on searches and the cursors of this server process."""

    per_minute: int
    waiting_limit_min: int | None = None
    _times: deque[float] = field(default_factory=deque)
    _cursors: OrderedDict[str, TicketQuery] = field(default_factory=OrderedDict)

    def admit(self, now: float) -> None:
        while self._times and now - self._times[0] >= 60:
            self._times.popleft()
        if len(self._times) >= self.per_minute:
            raise tool_error(
                "SEARCH_LIMIT", f"at most {self.per_minute} searches per minute; wait a moment"
            )
        self._times.append(now)

    def keep(self, query: TicketQuery, cursor: str | None) -> str | None:
        """A random token for the next page. The helpdesk's own cursor never leaves the server, so
        it cannot be changed or used with another search."""
        if cursor is None:
            return None
        token = secrets.token_urlsafe(12)
        self._cursors[token] = query.model_copy(update={"cursor": cursor})
        while len(self._cursors) > MAX_CURSORS:
            self._cursors.popitem(last=False)
        return token

    def next(self, token: str) -> TicketQuery:
        query = self._cursors.get(token)
        if query is None:
            raise tool_error("CURSOR_UNKNOWN", "start the search again without a cursor")
        return query


def enable(backend: McpBackend, section: TicketSearchSection) -> None:
    """Attach the desk when search is configured and the adapter has the methods. Whether it offers
    them now is asked at each call (``get_capabilities`` is asynchronous)."""
    if section.enabled and isinstance(backend.adapter, TicketSearch):
        backend.ticket_search = SearchDesk(section.max_per_minute, section.waiting_limit_min)


@dataclass(frozen=True)
class _Session:
    """One call: what the helpdesk offers and its names, read once."""

    backend: McpBackend
    desk: SearchDesk
    port: TicketSearch
    caps: AdapterCapabilities
    directory: CanonicalDirectory

    def visible(self, ticket: TicketListItem | CanonicalTicketBundle) -> bool:
        return is_visible(ticket.acl_scope, self.backend.auth.acl_scopes)

    def item(self, ticket: CanonicalTicketBundle) -> TicketListItem:
        """As the search would list it: "updated" has one meaning in an answer."""
        item = TicketListItem.of(ticket)
        if self.caps.ticket_list_updated == "last_contact":
            return item.model_copy(update={"updated_at": last_contact(ticket)})
        return item

    def status_name(self, ref: str) -> str:
        found = next((s.name for s in self.directory.statuses if s.ref == ref), ref)
        return _name(found)


def _record(backend: McpBackend, tool: str, flags: list[str], **outcome: object) -> None:
    """Every search, without its text or a hash of it (a short text could be guessed)."""
    fields: dict[str, object] = {"tool": tool, "flags": flags, **outcome}
    if backend.auth.staff_ref is not None:
        fields["staff_ref"] = backend.auth.staff_ref
    AuditTrailWriter(backend.db).append(backend.auth.tenant_id, "ticket_search", fields)


def _code(error: ToolError) -> str:
    return str(error).partition(":")[0]


@asynccontextmanager
async def _failures_recorded(
    backend: McpBackend, tool: str, flags: list[str]
) -> AsyncGenerator[None]:
    """A search that failed or was refused is in the audit trail too, with our code only."""
    try:
        yield
    except Exception as exc:
        code = _code(exc) if isinstance(exc, ToolError) else "INTERNAL_ERROR"
        _record(backend, tool, flags, status="FAILED", error_code=code)
        raise


async def _open(backend: McpBackend) -> _Session:
    desk, port = backend.ticket_search, backend.adapter
    if desk is None or not isinstance(port, TicketSearch):
        raise tool_error("TICKET_SEARCH_OFF")
    caps = await backend.answered(backend.capabilities)
    if not caps.supports_ticket_search:
        raise tool_error("TICKET_SEARCH_OFF", "this helpdesk connection offers no ticket search")
    desk.admit(backend.monotonic())
    directory = await backend.answered(
        lambda: backend.guarded(backend.adapter.list_directory_and_acl)
    )
    return _Session(backend, desk, port, caps, directory)


# ------------------------------------------------------------------ filters


def _name(text: str) -> str:
    return cut(" ".join(clean_text(text).split()), NAME_CHARS)


def _choices(items: Sequence[DirectoryItem]) -> str:
    named = [f"{_name(s.name)} ({s.ref})" for s in items[:MAX_NAMES]]
    more = [f"and {len(items) - MAX_NAMES} more"] if len(items) > MAX_NAMES else []
    return "; ".join([*named, *more]) or "none"


def _status_ref(typed: str, statuses: Sequence[DirectoryItem]) -> str:
    """The one status with this reference or name, never a guess."""
    if any(s.ref == typed for s in statuses):
        return typed
    wanted = " ".join(typed.split()).casefold()
    same = [s for s in statuses if " ".join(s.name.split()).casefold() == wanted]
    if len(same) == 1:
        return same[0].ref
    if same:
        raise tool_error(
            "STATUS_AMBIGUOUS", f"several statuses have this name, use one id: {_choices(same)}"
        )
    raise tool_error("STATUS_UNKNOWN", f"the statuses are: {_choices(statuses)}")


def _own_ref(session: _Session) -> str:
    ref = session.backend.auth.staff_ref
    if ref is None:
        raise tool_error(
            "STAFF_REF_MISSING", "mcp.staff_ref is not configured, so 'mine' is not known; ask who"
        )
    return ref


def _staff_ref(session: _Session, asked: Asked) -> str | None:
    if sum(map(bool, (asked.assigned_to, asked.mine, asked.unassigned))) > 1:
        raise tool_error("INVALID_FILTER", "use only one of assigned_to, mine and unassigned")
    ref = _own_ref(session) if asked.mine else asked.assigned_to
    if ref is None:
        return None
    known = session.directory.staff_access
    if known and ref not in known:
        raise tool_error("STAFF_UNKNOWN", "the helpdesk has no staff member with this id")
    return ref


def _start(day: date | None, plus: int = 0) -> datetime | None:
    if day is None:
        return None
    return datetime.combine(day, time(), UTC) + timedelta(days=plus)


def _query(session: _Session, asked: Asked, paging: Paging) -> TicketQuery:
    statuses = session.directory.statuses
    values: dict[str, object] = {
        "acl_scopes": session.backend.auth.acl_scopes,
        "text": asked.text,
        "status_refs": tuple(dict.fromkeys(_status_ref(s, statuses) for s in asked.status)),
        "state": asked.state,
        "assigned_staff_ref": _staff_ref(session, asked),
        "unassigned": asked.unassigned,
        "sort": paging.sort,
        "limit": paging.limit,
    }
    try:
        for name, (first, last) in (("created", asked.created), ("updated", asked.updated)):
            values[f"{name}_after"] = _start(first)
            values[f"{name}_before"] = _start(last, plus=1)
        return TicketQuery.model_validate(values)
    except (ValidationError, OverflowError):  # its message could quote the search text
        raise tool_error("INVALID_FILTER", "check the text and the dates") from None


# ------------------------------------------------------------------ rows


def _texts(item: TicketListItem) -> tuple[str, str]:
    """Subject and excerpt, masked before anything is shortened."""
    try:
        subject = SUBJECT.mask(read_cut(item.subject, None, SUBJECT))
        return subject, read_excerpt(item.excerpt, len(item.excerpt) >= MAX_EXCERPT)
    except Exception as exc:  # noqa: BLE001 - one bad ticket must not hide the others
        log.error("ticket text could not be processed: %s", type(exc).__name__)
        return UNREADABLE, ""


def _suspicious(item: TicketListItem) -> bool:
    raw = f"{item.subject}\n{item.excerpt}"
    try:
        return detect_prompt_injection(raw) or detect_prompt_injection(rule_text(raw))
    except Exception:  # noqa: BLE001 - as above
        return True


def _wrapped(text: str, limit: int) -> str:
    return wrap_untrusted(cut(" ".join(text.split()), limit), UNTRUSTED_TICKET_TAG)


def _row(session: _Session, item: TicketListItem) -> TicketRow:
    subject, excerpt = _texts(item)
    subject, excerpt = cut(subject, SUBJECT_CHARS), cut(excerpt, EXCERPT_CHARS)
    return TicketRow(
        ticket_id=item.ticket_id,
        number=item.number,
        subject=subject,
        excerpt=excerpt or None,
        status=session.status_name(item.status_ref),
        state=item.state,
        priority_ref=item.priority_ref,
        assigned_staff_ref=item.assigned_staff_ref,
        created_at=item.created_at,
        updated_at=item.updated_at,
        prompt_injection_suspected=_suspicious(item),
    )


def _sized(row: TicketRow, subject: int, excerpt: int) -> TicketRow:
    short = _wrapped(row.excerpt, excerpt) if row.excerpt and excerpt else None
    return row.model_copy(update={"subject": _wrapped(row.subject, subject), "excerpt": short})


def _fitting(result: TicketList) -> TicketList:
    """The same tickets with shorter texts, never fewer tickets: a page must not lose one."""
    for size in SIZES:
        exact = result.ticket_with_this_id
        fitted = result.model_copy(
            update={
                "ticket_with_this_id": exact and _sized(exact, *size),
                "tickets": [_sized(row, *size) for row in result.tickets],
            }
        )
        if tokens(fitted) <= MAX_OUTPUT_TOKENS:
            return fitted
    raise tool_error("RESULT_TOO_LARGE", "ask again with a smaller limit")


# ------------------------------------------------------------------ find


def _typed_id(text: str) -> str | None:
    """An id or number of one ticket as a person types it. A single word without a digit is a
    search text."""
    typed = _ID.fullmatch(text.strip())
    if typed is None or not any(c.isdigit() for c in typed.group(1)):
        return None
    return typed.group(1)


async def _by_id(session: _Session, text: str | None) -> TicketListItem | None:
    """The ticket whose id or number was typed, read directly because the index can lag. People
    type the number, so it goes before an equal id of another ticket. A ticket
    outside the scopes gives the same answer as one that does not exist."""
    wanted = _typed_id(text or "")
    if wanted is None:
        return None
    by_id = await _shown(session, wanted)
    if by_id is not None and (by_id.number or by_id.ticket_id) == wanted:
        return session.item(by_id)
    found = await _by_number(session, wanted) or by_id
    return session.item(found) if found is not None else None


async def _by_number(session: _Session, number: str) -> CanonicalTicketBundle | None:
    backend, port = session.backend, session.backend.adapter
    if not (session.caps.supports_ticket_finder and isinstance(port, TicketFinder)):
        return None
    ticket_id = await backend.answered(lambda: backend.guarded(lambda: port.find_ticket_id(number)))
    return await _shown(session, ticket_id) if ticket_id is not None else None


async def _shown(session: _Session, ticket_id: str) -> CanonicalTicketBundle | None:
    if not session.backend.in_test_list(ticket_id):
        return None
    found = await _bundle(session.backend, ticket_id)
    if found is None or not session.visible(found):
        return None
    # After a merge the helpdesk may answer with the other ticket.
    return found if session.backend.in_test_list(found.ticket_id) else None


async def _bundle(backend: McpBackend, ticket_id: str) -> CanonicalTicketBundle | None:
    async def read() -> CanonicalTicketBundle | None:
        try:
            return await backend.guarded(lambda: backend.adapter.get_ticket_bundle(ticket_id))
        except (NotFoundError, ValidationAdapterError):
            return None

    return await backend.answered(read)


async def _page(session: _Session, query: TicketQuery) -> TicketPage:
    if session.backend.test_ticket_allowlist is None:
        return await _visible_page(session, query)
    return await _test_page(session, query)


async def _test_page(session: _Session, query: TicketQuery) -> TicketPage:
    """Only tickets of the test. The pages are read here and no cursor is given: the number of
    pages would tell how many other tickets match, so also which words they contain. So would the
    error of a later page: it ends the search with what was found."""
    asked = query.model_copy(update={"limit": MAX_SEARCH_LIMIT})
    first = page = await _visible_page(session, asked)
    found = _of_the_test(session, first)
    for _ in range(TEST_PAGES - 1):
        if page.next_cursor is None or len(found) >= query.limit:
            break
        asked = asked.model_copy(update={"cursor": page.next_cursor})
        try:
            page = await _visible_page(session, asked)
        except ToolError as exc:
            log.warning("a later page of a test run's search failed: %s", _code(exc))
            break
        # A ticket that changes meanwhile can be on two pages.
        found |= {i: t for i, t in _of_the_test(session, page).items() if i not in found}
    only = {"items": list(found.values())[: query.limit], "next_cursor": None, "total": None}
    return first.model_copy(update=only)


def _of_the_test(session: _Session, page: TicketPage) -> dict[str, TicketListItem]:
    return {t.ticket_id: t for t in page.items if session.backend.in_test_list(t.ticket_id)}


async def _visible_page(session: _Session, query: TicketQuery) -> TicketPage:
    page = await _asked(session, query, lambda: session.port.search_tickets(query))
    kept = [item for item in page.items if session.visible(item)]
    if len(kept) == len(page.items):
        return page
    log.error("the adapter listed tickets outside the ACL scopes; they were dropped")
    return page.model_copy(update={"items": kept, "total": None})


async def _asked(session: _Session, query: TicketQuery, op: Callable[[], Awaitable[T]]) -> T:
    """A search or count. What the engineer can change is said; the adapter's words are not."""

    async def ask() -> T:
        try:
            return await session.backend.guarded(op)
        except CapabilityNotSupportedError:
            raise tool_error(
                "FILTER_NOT_SUPPORTED", "this helpdesk cannot apply one of the filters; use fewer"
            ) from None
        except ValidationAdapterError as exc:
            if query.text is None:
                raise
            log.warning("the adapter refused a text search: %s", type(exc).__name__)
            raise tool_error("SEARCH_TEXT_REFUSED", REFUSED) from None

    return await session.backend.answered(ask)


def _about_updated(session: _Session) -> list[str]:
    return [LAST_CONTACT] if session.caps.ticket_list_updated == "last_contact" else []


def about_test_list(backend: McpBackend) -> list[str]:
    return [] if backend.test_ticket_allowlist is None else [TEST_LIST]


def _note(session: _Session, query: TicketQuery, page: TicketPage) -> str:
    parts = [*about_test_list(session.backend), *_about_updated(session)]
    if query.text is not None:
        fields = ", ".join(_name(f) for f in page.searched_fields) or "unknown fields"
        parts.append(f"The text was compared with: {fields}. Nothing else was searched.")
    if page.may_lag:
        parts.append(LAG)
    return " ".join(parts)


async def find(backend: McpBackend, asked: Asked, paging: Paging) -> TicketList:
    flags = [*asked.names(), *(["next_page"] if paging.cursor is not None else [])]
    async with _failures_recorded(backend, "find_tickets", flags):
        found = await _find(backend, asked, paging)
        shown = found.shown + (found.ticket_with_this_id is not None)
        _record(backend, "find_tickets", flags, result_count=shown)
        return found


async def _find(backend: McpBackend, asked: Asked, paging: Paging) -> TicketList:
    if paging.cursor is not None and asked.names():
        raise tool_error("INVALID_FILTER", "a cursor continues its own search: pass only cursor")
    session = await _open(backend)
    if paging.cursor is None:
        query = _query(session, asked, paging)
        exact = await _by_id(session, query.text)
    else:
        query, exact = session.desk.next(paging.cursor), None
    page = await _page(session, query)
    result = TicketList(
        ticket_with_this_id=_row(session, exact) if exact is not None else None,
        tickets=[_row(session, item) for item in page.items],
        shown=len(page.items),
        total=page.total,
        next_cursor=session.desk.keep(query, page.next_cursor),
        searched_fields=[_name(f) for f in page.searched_fields] if query.text else [],
        note=_note(session, query, page),
    )
    return _fitting(result)


# ------------------------------------------------------------------ count


async def count(backend: McpBackend, asked: Asked) -> TicketCounts:
    async with _failures_recorded(backend, "count_tickets", asked.names()):
        counted, statuses = await _count(backend, asked)
        _record(backend, "count_tickets", asked.names(), result_count=statuses)
        return counted


async def _count(backend: McpBackend, asked: Asked) -> tuple[TicketCounts, int]:
    if backend.test_ticket_allowlist is not None:  # the helpdesk counts all tickets
        raise tool_error("COUNT_NOT_IN_A_TEST", COUNT_REFUSED)
    session = await _open(backend)
    query = _query(session, asked, Paging())
    counts = await _asked(session, query, lambda: session.port.count_tickets_by_status(query))
    numbers = [c.count for c in counts if c.count is not None]
    total = sum(numbers) if len(numbers) == len(counts) else None
    rows = [
        StatusTotal(
            status=session.status_name(c.status_ref), status_ref=c.status_ref, count=c.count
        )
        for c in counts
    ]
    result = TicketCounts(
        statuses=rows, total=total, note=" ".join([*_about_updated(session), LAG])
    )
    if tokens(result) <= MAX_OUTPUT_TOKENS:
        return result, len(counts)
    used = [row for row in rows if row.count != 0]
    omitted = len(rows) - len(used)
    short = result.model_copy(update={"statuses": used, "empty_statuses_omitted": omitted})
    return short, len(counts)
