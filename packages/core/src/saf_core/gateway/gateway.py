"""Tool Gateway: the single barrier for every adapter read and write of a run.

- Read tools are an allowlist; unknown tools fail closed.
- ``tenant_id`` / ``acl_scopes`` are injected from ``AuthContext``; arguments carrying them are
  refused (the model cannot widen its own access).
- Session read cache: an identical read is served from memory, not from the helpdesk.
- Per-ticket hard budget: at most ``max_reads`` read requests (cached or not — this is the loop
  cutoff), ``max_writes`` note writes and ``wall_clock_sec`` seconds.
- LoopCutoff: the ``max_repeated_identical``-th identical read in a row is served
  from the cache with ``loop_warning`` set (the caller adds a system hint); the budget still ends
  the loop with ``BudgetExceededError``.
- Every adapter call passes the run's ``EgressGuard``: adapter circuit breaker, token
  bucket / daily quota and the concurrency cap of the adapter/tenant.
- OCC: ``assert_version`` compares the version captured in NORMALIZE with the
  ticket's current version before a write; a mismatch raises ``StaleContextError``.
- Before writing, ``find_note_by_correlation_id`` is asked; an existing note is returned
  (no second POST). An unknown write outcome is reconciled the same way, never retried blindly.
- Mode A writes go through the execution ledger (``write_note_with_ledger``): PENDING is
  committed before the POST and a step in RECONCILING / AMBIGUOUS is never re-sent.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from saf_adapter_sdk import (
    AdapterError,
    CanonicalTicketBundle,
    NoteMarkerSource,
    NoteRef,
    SilentWriteFailureError,
    StaleContextError,
    TicketSystemAdapter,
    TransientNetworkError,
    WriteResult,
    is_same_version,
)

from ..knowledge.engine import KnowledgeEngine
from ..models import AuthContext
from ..reliability.ledger import (  # the write-error classification lives in reliability
    REFUSED_BEFORE_SEND,
    SENT_UNKNOWN_OUTCOME,
    ExecutionLedger,
    ExecutionResult,
    Finder,
    LedgerStep,
    StepKey,
    WriteNotConfirmedError,
)
from .circuit_breaker import CircuitOpenError
from .egress import EgressGuard, unlimited_guard
from .errors import (
    ArticleSearchFailedError,
    BudgetExceededError,
    GatewayError,
    RunTimeUpError,
    SwitchedOffError,
    ToolBudgetExceededError,
    ToolNotAllowedError,
    WriteOutcomeUnknownError,
)
from .own_notes import OwnNoteSearch, forgotten_note

__all__ = [
    "READ_TOOLS",
    "READ_TOOL_PARAMS",
    "WRITE_REFUSED",
    "Budget",
    "BudgetExceededError",
    "GatewayError",
    "NoteRequest",
    "SessionScope",
    "ToolBudgetExceededError",
    "ToolGateway",
    "ToolNotAllowedError",
    "WriteOutcomeUnknownError",
]

# Allowed parameter names per read tool; anything else fails closed (no TypeError from the adapter).
READ_TOOL_PARAMS: Mapping[str, frozenset[str]] = {
    "get_ticket_bundle": frozenset({"ticket_id"}),
    "list_audit_events": frozenset({"ticket_id"}),
    "get_customer_context": frozenset({"ticket_id"}),
    "list_templates": frozenset(),
    # Visibility is not a tool argument: it comes from the session (core.knowledge_visibility).
    "search_verified_knowledge": frozenset({"query"}),
}
READ_TOOLS = tuple(READ_TOOL_PARAMS)
_FORBIDDEN_ARGS = frozenset({"tenant_id", "acl_scopes", "acl_scope", "auth", "auth_ctx"})


log = logging.getLogger(__name__)


@contextmanager
def _search_errors() -> Iterator[None]:
    """An empty result would read as "there is no article"."""
    try:
        yield
    except sqlite3.Error as exc:
        # Without the message: it can quote the question.
        log.warning("knowledge search failed: %s", getattr(exc, "sqlite_errorname", "unknown"))
        raise ArticleSearchFailedError from None


@dataclass(frozen=True)
class Budget:
    max_reads: int = 8
    max_writes: int = 1
    wall_clock_sec: float = 60.0
    max_repeated_identical: int = 3


@dataclass(frozen=True)
class SessionScope:
    """Who runs (verified auth), on which ticket, for which reference time, budget and clock.

    ``ticket_id`` pins every ticket-scoped read and the write to the run's own ticket.
    ``egress`` holds the adapter/tenant limits shared across runs; without one, calls are not
    limited (MCP Mode B and unit tests).
    """

    auth: AuthContext
    ticket_id: str
    reference_time: datetime
    budget: Budget = field(default_factory=Budget)
    clock: Callable[[], float] = time.monotonic
    knowledge_visibility: Literal["public", "internal"] = "public"
    egress: EgressGuard | None = None


class ToolGateway:
    def __init__(
        self, adapter: TicketSystemAdapter, knowledge: KnowledgeEngine, scope: SessionScope
    ) -> None:
        self._adapter = adapter
        self._knowledge = knowledge
        self._auth = scope.auth
        self._ticket_id = scope.ticket_id
        self._ref = scope.reference_time
        self._visibility = scope.knowledge_visibility
        self.budget = scope.budget
        self._clock = scope.clock
        self._started = scope.clock()
        self._cache: dict[str, Any] = {}
        self._egress = scope.egress or unlimited_guard()
        self._last_read: str | None = None
        self._repeats = 0
        self.loop_warning = False  # the last read repeated an identical call too often
        self.loop_warnings = 0
        self.read_requests = 0
        self.adapter_reads = 0
        self.writes = 0

    # ------------------------------------------------------------------ guards
    def seconds_left(self) -> float:
        """What is left of the time of this run; never below 0."""
        return max(0.0, self.budget.wall_clock_sec - (self._clock() - self._started))

    def _check_clock(self) -> None:
        if self.seconds_left() <= 0:
            raise RunTimeUpError("per-ticket wall-clock budget exceeded")

    def _admit_read(self, tool: str, args: Mapping[str, Any]) -> None:
        _check_arguments(tool, args)
        self._check_ticket(args.get("ticket_id", self._ticket_id))
        self._check_clock()
        self.read_requests += 1
        if self.read_requests > self.budget.max_reads:
            raise ToolBudgetExceededError(f"more than {self.budget.max_reads} read calls")

    def _check_ticket(self, ticket_id: object) -> None:
        if ticket_id != self._ticket_id:
            raise ToolNotAllowedError("tools may only touch the ticket of this run")

    # ------------------------------------------------------------------ reads
    async def read(self, tool: str, args: Mapping[str, Any] | None = None) -> Any:
        """One read tool call. ``args`` is a single mapping (never ``**`` expanded from model
        output); ``ticket_id`` defaults to, and must equal, the run's ticket."""
        args = dict(args or {})
        self._admit_read(tool, args)
        if "ticket_id" in READ_TOOL_PARAMS[tool]:
            args = {**args, "ticket_id": self._ticket_id}  # defaults to the run's ticket
        self._track_repeats(_cache_key(tool, args))
        return await self._fetch(tool, args)

    def readable_articles(self) -> int:
        """How many articles ``search_verified_knowledge`` looks through. A local count, no
        read of the helpdesk, so it takes nothing from the budget."""
        with _search_errors():
            return self._knowledge.count_readable(self._auth, self._visibility, self._ref)

    def forget_reads(self) -> None:
        """The next read asks the helpdesk again."""
        self._cache.clear()

    def _track_repeats(self, key: str) -> None:
        """LoopCutoff: count identical reads in a row; from the ``max_repeated_identical``-th
        on, ``loop_warning`` is set (the result itself comes from the session cache)."""
        self._repeats = self._repeats + 1 if key == self._last_read else 1
        self._last_read = key
        self.loop_warning = self._repeats >= self.budget.max_repeated_identical
        self.loop_warnings += self.loop_warning

    async def _fetch(self, tool: str, args: Mapping[str, Any]) -> Any:
        key = _cache_key(tool, args)
        if key in self._cache:
            return self._cache[key]
        result = await self._dispatch(tool, args)
        self.adapter_reads += 1
        self._cache[key] = result
        return result

    async def _dispatch(self, tool: str, args: Mapping[str, Any]) -> Any:
        """Explicit adapter calls per tool (no dynamic attribute lookup, no ``**`` expansion)."""
        if tool == "search_verified_knowledge":
            query = str(args.get("query", ""))
            with _search_errors():
                return self._knowledge.search_verified_knowledge(
                    query, self._auth, self._visibility, self._ref
                )
        adapter, egress = self._adapter, self._egress
        if tool == "list_templates":
            return await egress.call(adapter.list_templates)
        ticket_id = str(args["ticket_id"])
        if tool == "get_customer_context":
            bundle = await self._fetch("get_ticket_bundle", {"ticket_id": ticket_id})
            return await egress.call(lambda: adapter.get_customer_context(bundle))
        if tool == "get_ticket_bundle":
            return await egress.call(lambda: adapter.get_ticket_bundle(ticket_id))
        return await egress.call(lambda: adapter.list_audit_events(ticket_id))

    # ------------------------------------------------------------------ OCC
    async def assert_version(self, ticket_id: str, expected_version: str) -> None:
        """The ticket's current version must still be the one read in NORMALIZE;
        otherwise ``StaleContextError`` (the run ends in STALE_CONTEXT_ABORT, nothing is sent)."""
        self._check_ticket(ticket_id)
        adapter = self._adapter
        current = await self._egress.call(lambda: adapter.get_ticket_version(ticket_id))
        if current == expected_version:
            return
        if not await self._egress.call(
            lambda: is_same_version(adapter, ticket_id, expected_version, current)
        ):
            raise StaleContextError(expected_version, current)

    async def find_note(self, ticket_id: str, correlation_id: str) -> NoteRef | None:
        """``find_note_by_correlation_id`` on the run's ticket through the egress guard (an open
        circuit raises ``EgressCircuitOpenError``; MCP Mode B looks up before its OCC check)."""
        self._check_ticket(ticket_id)
        return await self._find_note(ticket_id, correlation_id)

    async def note_markers(self, ticket_id: str) -> list[str] | None:
        """The markers of all notes on the run's ticket, for limits on notes; ``None``
        when the adapter does not offer this optional read."""
        self._check_ticket(ticket_id)
        adapter = self._adapter
        if not isinstance(adapter, NoteMarkerSource):
            return None
        return await self._egress.call(lambda: adapter.list_note_correlation_ids(ticket_id))

    async def read_whole_ticket(self, ticket_id: str) -> tuple[CanonicalTicketBundle, str | None]:
        """The ticket as it is now, before the size limit, and the agent's id in the helpdesk."""
        self._check_ticket(ticket_id)
        adapter = self._adapter
        bundle = await self._egress.call(lambda: adapter.get_ticket_bundle(ticket_id))
        caps = await adapter.get_capabilities()
        return bundle.untrimmed or bundle, caps.bot_actor_ref

    async def _find_note(self, ticket_id: str, correlation_id: str) -> NoteRef | None:
        adapter = self._adapter
        return await self._egress.call(
            lambda: adapter.find_note_by_correlation_id(ticket_id, correlation_id)
        )

    async def _add_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None
    ) -> WriteResult:
        adapter = self._adapter
        return await self._egress.call(
            lambda: adapter.add_internal_note(ticket_id, body, correlation_id, expected_version)
        )

    # ------------------------------------------------------------------ write
    def _admit_write(self, ticket_id: str) -> None:
        self._check_ticket(ticket_id)
        # No wall-clock check here: the single note write (often the escalation note after a
        # slow investigation) must not be refused by the read-loop clock. At most max_writes.
        if self.writes >= self.budget.max_writes:
            raise ToolBudgetExceededError(f"more than {self.budget.max_writes} note writes")
        self.writes += 1

    async def write_internal_note(
        self, ticket_id: str, body: str, correlation_id: str, expected_version: str | None
    ) -> WriteResult:
        """One note write with an immediate reconcile lookup (MCP Mode B; Mode A uses
        :meth:`write_note_with_ledger`)."""
        self._check_ticket(ticket_id)
        existing = await self._find_note(ticket_id, correlation_id)
        if existing is not None:
            return _existing(ticket_id, correlation_id, existing.note_id)
        self._admit_write(ticket_id)
        try:
            return await self._add_note(ticket_id, body, correlation_id, expected_version)
        except SENT_UNKNOWN_OUTCOME:
            # ADR-005, decided by phase: the adapter reports any error after its POST was sent
            # as one of these (read-back 429/401/404 included), so only reconciliation can tell.
            return await self._reconcile(ticket_id, correlation_id)
        except REFUSED_BEFORE_SEND:
            raise  # refused before the POST: nothing was written -> FAILED / STALE_CONTEXT_ABORT
        except AdapterError:
            # Unclassified: it may have happened after sending, so reconcile rather than fail.
            return await self._reconcile(ticket_id, correlation_id)

    async def _reconcile(self, ticket_id: str, correlation_id: str) -> WriteResult:
        """One immediate lookup (Mode B). A failing lookup leaves the outcome unknown (ADR-005):
        AMBIGUOUS, never FAILED. Mode A reconciles with backoff in ``WriteReconciler``."""
        try:
            found = await self._find_note(ticket_id, correlation_id)
        except (AdapterError, CircuitOpenError):
            raise WriteOutcomeUnknownError("reconciliation lookup failed") from None
        if found is None:
            raise WriteOutcomeUnknownError(f"no note found for correlation_id={correlation_id}")
        return WriteResult(
            ok=True, note_id=found.note_id, ticket_id=ticket_id, correlation_id=correlation_id
        )

    def note_finder(self, ticket_id: str) -> Finder:
        """``find_note_by_correlation_id`` on the run's ticket, as a ledger lookup. An open
        adapter circuit is reported as a failed lookup (``TransientNetworkError``): the
        reconciler then backs off; it never takes it for "no note"."""
        self._check_ticket(ticket_id)

        async def find(correlation_id: str) -> str | None:
            try:
                found = await self._find_note(ticket_id, correlation_id)
            except CircuitOpenError:
                raise TransientNetworkError("adapter circuit open during lookup") from None
            return None if found is None else found.note_id

        return find

    async def write_note_with_ledger(
        self,
        request: NoteRequest,
        ledger: ExecutionLedger,
        reconcile_window_sec: float,
        on_write: Callable[[WriteResult], None] | None = None,
    ) -> ExecutionResult:
        """EXECUTE_WITH_LEDGER: PENDING committed (``synchronous=FULL``) before the POST,
        no POST for a SUCCEEDED / RECONCILING / AMBIGUOUS step, and an unknown outcome returned
        as RECONCILING for the caller's ``WriteReconciler`` — never a blind retry. ``on_write``
        sees the adapter's answer to the POST (e.g. its ``already_existed``: the adapter's own
        lookup found a note another writer stored after ours missed it; MCP Mode B)."""
        self._check_ticket(request.ticket_id)

        async def post(correlation_id: str) -> str:  # the ledger row's id
            if request.still_allowed is not None and not request.still_allowed():
                raise SwitchedOffError("the AI was switched off before the note was sent")
            self._admit_write(request.ticket_id)
            result = await self._add_note(
                request.ticket_id, request.body, correlation_id, request.expected_version
            )
            if on_write is not None:
                on_write(result)
            return _confirmed_note_id(result)

        find = self.note_finder(request.ticket_id)

        async def find_earlier(correlation_id: str) -> str | None:  # before the POST only
            found = await find(correlation_id)
            return found or await self._forgotten_note(request, ledger)

        step = LedgerStep(
            key=request.key,
            payload_hash=request.payload_hash,
            correlation_id=request.correlation_id,
            action=post,
            lookup=find_earlier,
        )
        return await ledger.execute(
            step, reconcile_window_sec=reconcile_window_sec, refused=WRITE_REFUSED
        )

    async def _forgotten_note(self, request: NoteRequest, ledger: ExecutionLedger) -> str | None:
        """The note that a restored database does not know. An error stops the write."""
        try:
            return await forgotten_note(self, request, ledger)
        except CircuitOpenError:
            raise TransientNetworkError("adapter circuit open during lookup") from None


@dataclass(frozen=True)
class NoteRequest:
    """One internal-note write under the execution ledger. ``body`` only goes to the adapter;
    the ledger stores IDs and hashes."""

    key: StepKey
    payload_hash: str
    ticket_id: str
    body: str
    correlation_id: str
    expected_version: str | None
    #: How to recognise this note after a restore, whatever version wrote it.
    own_note: OwnNoteSearch | None = None
    #: Asked directly before the note is sent; ``None``: the note holds no text of a model.
    still_allowed: Callable[[], bool] | None = None


#: Errors of a ledger-guarded note write that mean nothing was sent (the step becomes FAILED):
#: the adapter's refusals, gateway refusals (budget, foreign ticket) and an unconfirmed write.
WRITE_REFUSED: tuple[type[BaseException], ...] = (
    *REFUSED_BEFORE_SEND,
    GatewayError,
    WriteNotConfirmedError,
)


def _confirmed_note_id(result: WriteResult) -> str:
    """Only a confirmed, real write counts. ``ok=False`` or a dry run: nothing was stored
    (refused, the step is FAILED). ``ok`` without a note id: the note was sent but its id is
    unknown, so the write is reconciled by correlation id (ADR-005) — never re-posted."""
    if not result.ok or result.dry_run:
        raise WriteNotConfirmedError("the adapter did not confirm a stored note")
    if result.note_id is None:
        raise SilentWriteFailureError("the adapter confirmed a write without a note id")
    return result.note_id


def _cache_key(tool: str, args: Mapping[str, Any]) -> str:
    return json.dumps([tool, args], sort_keys=True, default=str)


def _check_arguments(tool: str, args: Mapping[str, Any]) -> None:
    """Allowlisted tool, no auth arguments, only the tool's own parameter names."""
    allowed = READ_TOOL_PARAMS.get(tool)
    if allowed is None:
        raise ToolNotAllowedError(f"tool {tool!r} is not an allowed read tool")
    if _FORBIDDEN_ARGS & set(args):
        raise ToolNotAllowedError("tenant and ACL scope come only from the auth context")
    if set(args) - allowed:
        raise ToolNotAllowedError(f"unexpected arguments for {tool!r}")


def _existing(ticket_id: str, correlation_id: str, note_id: str) -> WriteResult:
    return WriteResult(
        ok=True,
        note_id=note_id,
        ticket_id=ticket_id,
        correlation_id=correlation_id,
        already_existed=True,
    )
