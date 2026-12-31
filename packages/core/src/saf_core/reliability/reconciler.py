"""Read-after-Timeout reconciliation (ADR-005: timeout ≠ error).

A write whose outcome is unknown is RECONCILING until ``reconcile_deadline_at`` (set to
``now + reconcile_window_sec`` when the timeout happened). The reconciler looks the write up by
its correlation id once right away and then after each backoff wait (15 s → 45 s → 2 min → 5 min,
the last interval repeated, every wait truncated at the deadline), and never re-sends it:

- found → SUCCEEDED with the external reference;
- not found at the deadline, adapter ``supports_hard_abort_timeout=True`` → FAILED (branch A:
  the write was aborted, an explicit retry with the same correlation id is safe);
- not found, ``supports_hard_abort_timeout=False`` (or the last lookup itself failed, so absence
  was never proven) → AMBIGUOUS and the step goes to a human with ``AMBIGUOUS_WRITE_OUTCOME``
  (branch B).

Time is injected (``ExecutionLedger.clock`` and ``sleep_fn``), so tests of 180-300 s windows run
instantly.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from saf_adapter_sdk import AdapterCapabilities, AdapterError

from .ledger import (
    REFUSED_BEFORE_SEND,
    ExecutionLedger,
    ExecutionResult,
    Finder,
    LedgerEntry,
    LedgerStatus,
    LedgerStep,
    StepChange,
    StepKey,
)

log = logging.getLogger(__name__)

AMBIGUOUS_WRITE_OUTCOME = "AMBIGUOUS_WRITE_OUTCOME"
PARTIAL_FAILURE_REASON = "PARTIAL_FAILURE"
DEFAULT_BACKOFF_SEC: tuple[float, ...] = (15, 45, 120, 300)
SleepFn = Callable[[float], Awaitable[None]]
L = LedgerStatus


@dataclass(frozen=True)
class HumanReviewRequest:
    """What a human gets: IDs only (Zero-PII), never ticket text."""

    key: StepKey
    correlation_id: str
    reason: str
    ticket_id: str | None = None


class HumanQueue(Protocol):
    async def queue_for_human_approval(self, request: HumanReviewRequest) -> bool | None:
        """Keep one open request per ``request.key``. The key of a run that could not process its
        ticket is the same for all events of the ticket: when a person has already closed that
        request, the queue opens it again. ``False``: it was not kept, so it is asked again."""
        ...

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        """The step a request was queued for settled without a human (an AMBIGUOUS write was
        found later): the queue resolves or withdraws that request."""
        ...


@dataclass(frozen=True)
class ReconcileSettings:
    window_sec: float
    hard_abort: bool
    backoff_sec: tuple[float, ...] = DEFAULT_BACKOFF_SEC

    def __post_init__(self) -> None:
        if self.window_sec <= 0:
            raise ValueError("window_sec must be positive")
        if not self.backoff_sec or any(b <= 0 for b in self.backoff_sec):
            raise ValueError("backoff_sec needs at least one positive interval")

    @classmethod
    def from_capabilities(cls, caps: AdapterCapabilities) -> ReconcileSettings:
        return cls(float(caps.reconcile_window_sec), caps.supports_hard_abort_timeout)


class WriteReconciler:
    def __init__(
        self,
        ledger: ExecutionLedger,
        settings: ReconcileSettings,
        *,
        human_queue: HumanQueue | None = None,
        sleep_fn: SleepFn = asyncio.sleep,
    ) -> None:
        self.ledger = ledger
        self.settings = settings
        self.human_queue = human_queue
        self.sleep_fn = sleep_fn

    # ------------------------------------------------------------------ entry points
    async def execute(
        self,
        step: LedgerStep,
        refused: tuple[type[BaseException], ...] = REFUSED_BEFORE_SEND,
        failed_status: LedgerStatus = L.FAILED,
    ) -> ExecutionResult:
        """``ExecutionLedger.execute`` followed, when the outcome is unknown, by ``reconcile``.
        ``failed_status`` replaces FAILED (PARTIAL_FAILURE for a later step of a chain)."""
        result = await self.ledger.execute(
            step,
            reconcile_window_sec=self.settings.window_sec,
            refused=refused,
            failed_status=failed_status,
        )
        if result.status == L.RECONCILING:
            return await self.reconcile(result.key, step.lookup, failed_status=failed_status)
        if result.status == L.AMBIGUOUS and result.blocked:
            return await self.recheck_ambiguous(result.key, step.lookup)
        return result

    def recover_expired_leases(self, now: datetime | None = None) -> list[StepKey]:
        """PENDING steps with an expired lease (their worker died) → RECONCILING.

        Never FAILED and never a new POST: the next ``execute`` / ``reconcile`` of the step only
        looks the write up. Returns the keys that were moved.
        """
        moment = now or self.ledger.clock()
        moved = []
        for key in self.ledger.expired_pending(moment):
            _, changed = self.ledger.try_recover_expired(key, self.settings.window_sec)
            if changed:  # only rows this call moved (another worker may have recovered some)
                moved.append(key)
        return moved

    async def reconcile(
        self, key: StepKey, lookup: Finder, *, failed_status: LedgerStatus = L.FAILED
    ) -> ExecutionResult:
        """Look the write up by the row's correlation id with backoff until found or the
        deadline passes. A step another worker already settled is returned as
        it is."""
        entry = self.ledger.get(key)
        if entry is None:
            raise ValueError("no ledger step to reconcile")
        if entry.status != L.RECONCILING:
            return _settled(entry)
        deadline = entry.reconcile_deadline_at or self.ledger.clock()
        proven_absent = False
        for wait in self._waits(deadline):
            if wait > 0:
                await self.sleep_fn(wait)
            found = await _lookup_once(lookup, entry.correlation_id)
            if found.ref is not None:
                return self._found(key, found.ref)
            proven_absent = found.succeeded
        return await self._window_expired(key, proven_absent, failed_status)

    async def reconcile_once(
        self, key: StepKey, lookup: Finder, *, failed_status: LedgerStatus = L.FAILED
    ) -> ExecutionResult:
        """One lookup and no backoff sleep, for callers that must not block (MCP Mode B tool
        calls): found → SUCCEEDED; not found before ``reconcile_deadline_at`` → the step
        stays RECONCILING (blocked, the next call looks again); at or after the deadline →
        branch A / B exactly as :meth:`reconcile`. Never a POST."""
        entry = self.ledger.get(key)
        if entry is None:
            raise ValueError("no ledger step to reconcile")
        if entry.status != L.RECONCILING:
            return _settled(entry)
        found = await _lookup_once(lookup, entry.correlation_id)
        if found.ref is not None:
            return self._found(key, found.ref)
        deadline = entry.reconcile_deadline_at or self.ledger.clock()
        if self.ledger.clock() < deadline:
            return _settled(entry, blocked=True)
        return await self._window_expired(key, found.succeeded, failed_status)

    async def recheck_ambiguous(self, key: StepKey, lookup: Finder) -> ExecutionResult:
        """One lookup for an AMBIGUOUS step (never a POST): a note that turned up after the
        window settles the step as SUCCEEDED; otherwise it stays AMBIGUOUS (blocked)."""
        entry = self.ledger.get(key)
        if entry is None:
            raise ValueError("no ledger step to recheck")
        if entry.status != L.AMBIGUOUS:
            return _settled(entry)
        found = await _lookup_once(lookup, entry.correlation_id)
        if found.ref is None:
            return _settled(entry, blocked=True)
        done = self._found(key, found.ref)
        if done.status == L.SUCCEEDED:  # the human asked to decide is no longer needed
            await self._withdraw(key, entry.correlation_id, AMBIGUOUS_WRITE_OUTCOME)
        return done

    def _found(self, key: StepKey, ref: str) -> ExecutionResult:
        change = StepChange(ref=ref)
        done = self.ledger.transition(key, L.SUCCEEDED, {L.RECONCILING, L.AMBIGUOUS}, change)
        return _settled(done)

    async def queue_partial_failure(self, failed: ExecutionResult) -> None:
        await self._queue(failed.key, failed.correlation_id, PARTIAL_FAILURE_REASON)

    # ------------------------------------------------------------------ internals
    def _waits(self, deadline: datetime) -> list[float]:
        """An immediate lookup, then the backoff waits truncated at the deadline (planned once,
        so a sleep that returns early cannot make the loop endless); only the immediate lookup
        when the deadline already passed."""
        remaining = (deadline - self.ledger.clock()).total_seconds()
        if remaining <= 0:
            return [0.0]
        backoff = self.settings.backoff_sec
        waits: list[float] = [0.0]  # look once right away: a write committed before its timeout
        for interval in itertools.chain(backoff, itertools.repeat(backoff[-1])):
            if remaining <= 0:
                return waits
            wait = min(interval, remaining)
            waits.append(wait)
            remaining -= wait
        raise AssertionError("unreachable")  # pragma: no cover

    async def _window_expired(
        self, key: StepKey, proven_absent: bool, failed_status: LedgerStatus
    ) -> ExecutionResult:
        """Branch A / B; the result always comes from the row as it now is (another worker may
        have settled it meanwhile)."""
        target = failed_status if proven_absent and self.settings.hard_abort else L.AMBIGUOUS
        done, changed = self.ledger.try_transition(key, target, {L.RECONCILING})
        if changed and target == L.AMBIGUOUS:  # only the worker that made it AMBIGUOUS asks
            await self._queue(key, done.correlation_id, AMBIGUOUS_WRITE_OUTCOME)
        return _settled(done)

    async def _queue(self, key: StepKey, correlation_id: str, reason: str) -> None:
        if self.human_queue is None:
            # A production host must wire a HumanQueue: nobody will be told.
            log.error("no human queue configured: %s for step %d", reason, key.step_index)
            return
        await self.human_queue.queue_for_human_approval(
            HumanReviewRequest(key=key, correlation_id=correlation_id, reason=reason)
        )

    async def _withdraw(self, key: StepKey, correlation_id: str, reason: str) -> None:
        if self.human_queue is None:
            return
        await self.human_queue.withdraw_human_review(
            HumanReviewRequest(key=key, correlation_id=correlation_id, reason=reason)
        )


@dataclass(frozen=True)
class _Lookup:
    ref: str | None
    succeeded: bool  # False: the lookup itself failed, so it proves nothing


_ERROR_CODES = {L.FAILED: "WRITE_NOT_STORED", L.AMBIGUOUS: "WRITE_OUTCOME_UNKNOWN"}


def _settled(entry: LedgerEntry, blocked: bool = False) -> ExecutionResult:
    return ExecutionResult(
        key=entry.key,
        status=entry.status,
        correlation_id=entry.correlation_id,
        external_result_ref=entry.external_result_ref,
        blocked=blocked,
        error_code=f"WRITE_BLOCKED_{entry.status}" if blocked else _ERROR_CODES.get(entry.status),
    )


async def _lookup_once(lookup: Finder, correlation_id: str) -> _Lookup:
    try:
        return _Lookup(await lookup(correlation_id), True)
    except AdapterError as exc:
        log.warning("reconcile lookup failed: %s", type(exc).__name__)
        return _Lookup(None, False)
