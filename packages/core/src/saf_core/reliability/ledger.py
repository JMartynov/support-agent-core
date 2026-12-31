"""Execution Ledger (ADR-005): two-phase writes with a lease and no blind retries.

Every mutating adapter call is preceded by a committed PENDING row ``(tenant_id,
idempotency_key, step_index)`` on the ``synchronous=FULL`` ledger connection. The row's status
then decides what a repeated call may do:

========================  =====================================================================
Existing row              Repeated call
========================  =====================================================================
none / FAILED             lease taken, the step runs (FAILED = nothing was written: safe retry,
                          also with another payload, whose hash replaces the old one)
SUCCEEDED                 cached ``external_result_ref``, 0 network calls
PENDING, lease valid      ``InProgressError`` (another worker is executing it)
PENDING, lease expired    moved to RECONCILING (the worker died): reconcile, never re-POST
RECONCILING               reconcile only (lookup by correlation id), never re-POST
AMBIGUOUS / PARTIAL_...   blocked: the current status is returned, a human decides
other ``payload_hash``    ``IdempotencyPayloadMismatchError`` (any status but FAILED)
========================  =====================================================================

One exception: when the ticket itself is gone, its open notes end as FAILED although
their outcome is unknown; the audit trail says so (``ticket_unavailable``). A repeat looks the note
up before it writes, as every first attempt does.

Status changes are conditional updates (``WHERE status IN (...)``), so a concurrent worker can
never move a row backwards. Only IDs and hashes are stored (ADR-010).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from saf_adapter_sdk import (
    AdapterError,
    AuthError,
    CapabilityNotSupportedError,
    NotFoundError,
    RateLimitError,
    SilentWriteFailureError,
    StaleContextError,
    ValidationAdapterError,
    WriteNotSentError,
    WriteTimeoutUnknownOutcome,
)
from saf_storage_sqlite import (
    Database,
    IdempotencyPayloadMismatchError,
    LeaseClaim,
    claim_lease,
    get_ledger_step,
    list_reconcilable,
)

from .restore import RestoreState

if TYPE_CHECKING:
    from .reconciler import WriteReconciler

log = logging.getLogger(__name__)

Clock = Callable[[], datetime]
Action = Callable[[str], Awaitable[str]]
#: Finds an earlier write by its correlation id: the external reference, or ``None``.
Finder = Callable[[str], Awaitable[str | None]]

#: Adapter contract (docs/adapter-interface.md): an error after the POST was sent is raised as
#: one of these, whatever its cause; only reconciliation can tell whether the write landed.
SENT_UNKNOWN_OUTCOME: tuple[type[AdapterError], ...] = (
    SilentWriteFailureError,
    WriteTimeoutUnknownOutcome,
)
#: Adapter errors raised *before* the POST that mean nothing was stored: the OCC version check,
#: validation, auth, a missing ticket or capability, rate limiting, and a connection that was never
#: opened. It is about this attempt only: a step that is unclear already stays unclear, because it
#: is not sent again.
REFUSED_BEFORE_SEND: tuple[type[AdapterError], ...] = (
    StaleContextError,
    ValidationAdapterError,
    AuthError,
    NotFoundError,
    CapabilityNotSupportedError,
    RateLimitError,
    WriteNotSentError,
)


class LedgerStatus(StrEnum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    RECONCILING = "RECONCILING"
    AMBIGUOUS = "AMBIGUOUS"
    PARTIAL_FAILURE = "PARTIAL_FAILURE"


L = LedgerStatus


class LedgerError(Exception):
    code = "LEDGER_ERROR"


class InProgressError(LedgerError):
    """Another worker holds a valid lease on this step."""

    code = "WRITE_IN_PROGRESS"


class WriteNotConfirmedError(LedgerError):
    """The adapter answered without a stored write (``ok=False`` or a dry run)."""

    code = "WRITE_NOT_CONFIRMED"


class LastWriteNotRecordedError(LedgerError):
    """The mark that shows a later restore could not be written, so nothing was sent."""

    code = "LAST_WRITE_NOT_RECORDED"


def _iso(moment: datetime) -> str:
    """Fixed-width ISO-8601 UTC, so stored timestamps compare correctly as text."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


def _parse(value: object) -> datetime | None:
    return None if value is None else datetime.fromisoformat(str(value))


def utc_clock() -> datetime:
    return datetime.now(UTC)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class KeyParts:
    """The inputs of the canonical idempotency key."""

    tenant_id: str
    external_ticket_id: str
    last_msg_hash: str
    workflow_ver: str
    action_type: str


def idempotency_key(parts: KeyParts) -> str:
    """``sha256(tenant_id + external_ticket_id + last_msg_hash + workflow_ver + action_type)``,
    with the parts JSON-encoded so field boundaries cannot shift."""
    fields = [
        parts.tenant_id,
        parts.external_ticket_id,
        parts.last_msg_hash,
        parts.workflow_ver,
        parts.action_type,
    ]
    return _sha256(json.dumps(fields, separators=(",", ":"), ensure_ascii=False))


def payload_hash(payload: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON of the write payload (sorted keys, no whitespace)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return _sha256(canonical)


@dataclass(frozen=True)
class StepKey:
    tenant_id: str
    idempotency_key: str
    step_index: int = 0

    def as_tuple(self) -> tuple[str, str, int]:
        return self.tenant_id, self.idempotency_key, self.step_index


@dataclass(frozen=True)
class StepChange:
    """Column changes that go with a status transition."""

    ref: str | None = None  # external_result_ref
    deadline: datetime | None = None  # reconcile_deadline_at
    bump_attempts: bool = False


@dataclass(frozen=True)
class LedgerEntry:
    key: StepKey
    status: LedgerStatus
    payload_hash: str
    correlation_id: str
    attempts: int
    lease_owner: str | None
    lease_expires_at: datetime | None
    reconcile_deadline_at: datetime | None
    external_result_ref: str | None

    @classmethod
    def from_row(cls, row: Mapping[str, Any]) -> LedgerEntry:
        return cls(
            key=StepKey(str(row["tenant_id"]), str(row["idempotency_key"]), int(row["step_index"])),
            status=LedgerStatus(str(row["status"])),
            payload_hash=str(row["payload_hash"]),
            correlation_id=str(row["correlation_id"]),
            attempts=int(row["attempts"]),
            lease_owner=row["lease_owner"],
            lease_expires_at=_parse(row["lease_expires_at"]),
            reconcile_deadline_at=_parse(row["reconcile_deadline_at"]),
            external_result_ref=row["external_result_ref"],
        )


@dataclass(frozen=True)
class LedgerStep:
    """One mutating call: ``action(correlation_id)`` performs it and returns the external
    reference; ``lookup`` finds a write by correlation id. Both get the correlation id stored in
    the ledger row, which is this step's own on the first attempt and the first attempt's on a
    retry after FAILED."""

    key: StepKey
    payload_hash: str
    correlation_id: str
    action: Action
    lookup: Finder


@dataclass(frozen=True)
class ExecutionResult:
    key: StepKey
    status: LedgerStatus
    correlation_id: str
    external_result_ref: str | None = None
    skipped_duplicate: bool = False  # SUCCEEDED row reused, 0 network calls
    already_existed: bool = False  # found by correlation id before posting
    blocked: bool = False  # RECONCILING / AMBIGUOUS / PARTIAL_FAILURE: no POST was made
    error_code: str | None = None


@dataclass(frozen=True)
class MultiStepResult:
    status: LedgerStatus
    completed: tuple[int, ...]
    failed: tuple[int, ...]
    not_started: tuple[int, ...]
    results: tuple[ExecutionResult, ...]


def _default_owner() -> str:
    return f"worker-{os.getpid()}-{uuid.uuid4().hex[:8]}"


class ExecutionLedger:
    """Two-phase, lease-guarded execution of mutating steps."""

    def __init__(
        self,
        db: Database,
        *,
        clock: Clock = utc_clock,
        lease_sec: float = 120.0,
        owner: str | None = None,
    ) -> None:
        if lease_sec <= 0:
            raise ValueError("lease_sec must be positive")
        self.db = db
        self.clock = clock
        self.lease_sec = lease_sec
        self.owner = owner or _default_owner()
        #: Is this database an older copy that does not know every write?
        self.restore = RestoreState(db, lambda: self.clock())

    # ------------------------------------------------------------------ storage
    def connect(self) -> sqlite3.Connection:
        """The ledger connection: WAL, ``synchronous=FULL``."""
        return self.db.connect("ledger")

    def get(self, key: StepKey) -> LedgerEntry | None:
        conn = self.connect()
        try:
            row = get_ledger_step(conn, *key.as_tuple())
        finally:
            conn.close()
        return None if row is None else LedgerEntry.from_row(row)

    # For the search of a lost note every tenant counts: they can share a helpdesk.
    def known_markers(self, markers: Collection[str]) -> set[str]:
        """Which of these correlation ids belong to a step in this database, in any state."""
        return self._column(
            "SELECT correlation_id FROM execution_ledger "
            "WHERE correlation_id IN (SELECT value FROM json_each(?))",
            markers,
        )

    def known_results(self, refs: Collection[str]) -> set[str]:
        """Which of these ids a step in this database has as its result."""
        return self._column(
            "SELECT external_result_ref FROM execution_ledger "
            "WHERE external_result_ref IN (SELECT value FROM json_each(?))",
            refs,
        )

    def tenants(self) -> set[str]:
        return self._column("SELECT DISTINCT tenant_id FROM execution_ledger")

    def _column(self, sql: str, values: Collection[str] | None = None) -> set[str]:
        params = () if values is None else (json.dumps(sorted(values)),)
        with closing(self.connect()) as conn:
            return {str(row[0]) for row in conn.execute(sql, params).fetchall()}

    def may_have_forgotten(self, message_at: datetime) -> bool:
        """See ``RestoreState``; an error of its file stops the write."""
        try:
            return self.restore.may_have_forgotten(message_at)
        except (OSError, sqlite3.Error) as exc:
            raise LastWriteNotRecordedError(type(exc).__name__) from None

    def _lease(self) -> tuple[str, str]:
        return self.owner, _iso(self.clock() + timedelta(seconds=self.lease_sec))

    def acquire(
        self, key: StepKey, payload_hash: str, correlation_id: str
    ) -> tuple[LedgerEntry, bool]:
        """Commit PENDING with this worker's lease; ``(entry, True)`` when the step may run.

        Raises ``IdempotencyPayloadMismatchError`` (other payload) and ``InProgressError``
        (valid foreign lease). Any other existing row is returned as ``(entry, False)``.
        """
        conn = self.connect()
        try:
            owner, expires = self._lease()
            claim = LeaseClaim(key.as_tuple(), payload_hash, correlation_id, owner, expires)
            row, claimed = claim_lease(conn, claim)
        finally:
            conn.close()
        entry = LedgerEntry.from_row(row)
        if not claimed and entry.payload_hash != payload_hash:
            raise IdempotencyPayloadMismatchError(
                f"ledger step {key.idempotency_key[:12]}…/{key.step_index} exists with a "
                "different payload hash"
            )
        if not claimed and self._leased_elsewhere(entry):
            raise InProgressError(f"step {key.step_index} is leased by another worker")
        return entry, claimed

    def _leased_elsewhere(self, entry: LedgerEntry) -> bool:
        """PENDING with a lease that has not expired yet: its worker is still executing."""
        if entry.status != L.PENDING or entry.lease_expires_at is None:
            return False
        return entry.lease_expires_at >= self.clock()

    def renew_lease(self, key: StepKey) -> bool:
        """Extend this worker's lease on its PENDING step; ``False`` when it is not ours."""
        owner, expires = self._lease()
        now = _iso(self.clock())
        return self._update(  # an expired lease may already be in recovery: never extend it
            "UPDATE execution_ledger SET lease_expires_at = ?, updated_at = ? "
            "WHERE tenant_id = ? AND idempotency_key = ? AND step_index = ? "
            "AND status = 'PENDING' AND lease_owner = ? AND lease_expires_at >= ?",
            (expires, now, *key.as_tuple(), owner, now),
        )

    def transition(
        self,
        key: StepKey,
        to: LedgerStatus,
        from_: Collection[LedgerStatus],
        change: StepChange | None = None,
    ) -> LedgerEntry:
        """Move the step to ``to`` only if it is in ``from_``; returns the row as it now is."""
        return self.try_transition(key, to, from_, change)[0]

    def try_transition(
        self,
        key: StepKey,
        to: LedgerStatus,
        from_: Collection[LedgerStatus],
        change: StepChange | None = None,
    ) -> tuple[LedgerEntry, bool]:
        """``transition`` that also says whether this call made the change (``False``: the row
        was not in ``from_``, e.g. another worker settled it first)."""
        change = change or StepChange()
        allowed = sorted(str(s) for s in from_)
        marks = ", ".join("?" for _ in allowed)
        changed = self._update(
            "UPDATE execution_ledger SET status = ?, "  # noqa: S608 - placeholders only
            "external_result_ref = COALESCE(?, external_result_ref), "
            "reconcile_deadline_at = COALESCE(?, reconcile_deadline_at), "
            "attempts = attempts + ?, updated_at = ? "
            "WHERE tenant_id = ? AND idempotency_key = ? AND step_index = ? "
            f"AND status IN ({marks})",
            (
                str(to),
                change.ref,
                None if change.deadline is None else _iso(change.deadline),
                int(change.bump_attempts),
                _iso(self.clock()),
                *key.as_tuple(),
                *allowed,
            ),
        )
        entry = self.get(key)
        assert entry is not None, "transition of a missing ledger step"
        if entry.status != to:
            log.warning(
                "ledger step %s/%d stayed %s (wanted %s)",
                key.idempotency_key[:12],
                key.step_index,
                entry.status,
                to,
            )
        return entry, changed

    def settle_unchanged(
        self, seen: LedgerEntry, to: LedgerStatus, updated_at: str
    ) -> tuple[LedgerEntry, bool]:
        """What a person decided about the step they saw. Not if anything happened to it since:
        a step that is leased again has the same status, but may be writing now."""
        changed = self._update(
            "UPDATE execution_ledger SET status = ?, updated_at = ? "
            "WHERE tenant_id = ? AND idempotency_key = ? AND step_index = ? "
            "AND status = ? AND updated_at = ?",
            (str(to), _iso(self.clock()), *seen.key.as_tuple(), str(seen.status), updated_at),
        )
        entry = self.get(seen.key)
        assert entry is not None, "a person settled a missing ledger step"
        return entry, changed

    def start_reconciling(self, key: StepKey, window_sec: float) -> LedgerEntry:
        """PENDING → RECONCILING: ``attempts`` + 1, ``reconcile_deadline_at = now + window``."""
        deadline = self.clock() + timedelta(seconds=window_sec)
        change = StepChange(deadline=deadline, bump_attempts=True)
        return self.transition(key, L.RECONCILING, {L.PENDING}, change)

    def recover_expired(self, key: StepKey, window_sec: float) -> LedgerEntry:
        """PENDING with an expired lease → RECONCILING. The expiry is re-checked in
        the same UPDATE, so a stale list never moves a step that was leased again meanwhile."""
        return self.try_recover_expired(key, window_sec)[0]

    def try_recover_expired(self, key: StepKey, window_sec: float) -> tuple[LedgerEntry, bool]:
        """``recover_expired`` that also says whether this call moved the step."""
        now = self.clock()
        deadline = _iso(now + timedelta(seconds=window_sec))
        changed = self._update(
            "UPDATE execution_ledger SET status = 'RECONCILING', reconcile_deadline_at = ?, "
            "attempts = attempts + 1, updated_at = ? "
            "WHERE tenant_id = ? AND idempotency_key = ? AND step_index = ? "
            "AND status = 'PENDING' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
            (deadline, _iso(now), *key.as_tuple(), _iso(now)),
        )
        entry = self.get(key)
        assert entry is not None, "recovery of a missing ledger step"
        return entry, changed

    def expired_pending(self, now: datetime) -> list[StepKey]:
        """PENDING steps whose lease expired before ``now``."""
        conn = self.connect()
        try:
            rows = list_reconcilable(conn, _iso(now))
        finally:
            conn.close()
        return [LedgerEntry.from_row(r).key for r in rows]

    def _update(self, sql: str, params: Sequence[object]) -> bool:
        conn = self.connect()
        try:
            return conn.execute(sql, tuple(params)).rowcount == 1
        finally:
            conn.close()

    # ------------------------------------------------------------------ execution
    async def execute(
        self,
        step: LedgerStep,
        *,
        reconcile_window_sec: float,
        refused: tuple[type[BaseException], ...] = REFUSED_BEFORE_SEND,
        failed_status: LedgerStatus = L.FAILED,
    ) -> ExecutionResult:
        """Run one step under the ledger. Returns SUCCEEDED, or RECONCILING when the outcome is
        unknown (the caller reconciles), or a blocked result; ``refused`` errors (nothing was
        sent) mark the step ``failed_status`` (FAILED, or PARTIAL_FAILURE for a later step of a
        chain) and are re-raised."""
        entry, claimed = self.acquire(step.key, step.payload_hash, step.correlation_id)
        if not claimed:
            return self._existing(entry, reconcile_window_sec)
        attempt = _Attempt(step, entry.correlation_id, failed_status)
        try:
            found = await step.lookup(attempt.correlation_id)
        except BaseException:
            self.transition(step.key, failed_status, {L.PENDING})  # nothing was sent yet
            raise
        if found is not None:
            done = self.transition(step.key, L.SUCCEEDED, {L.PENDING}, StepChange(ref=found))
            return _result(done, already_existed=True)
        self._mark_write(attempt)
        return await self._send(attempt, reconcile_window_sec, refused)

    def notice_restore(self) -> None:
        """Before an approval is used: from then on a missing record of it means a restore."""
        try:
            self.restore.restored_at()
        except (OSError, sqlite3.Error) as exc:
            raise LastWriteNotRecordedError(type(exc).__name__) from None

    def was_restored_since(self, moment: datetime) -> bool:
        """A record from after this moment may be missing. Not known counts as yes."""
        try:
            return self.restore.restored_at() > moment
        except (OSError, sqlite3.Error):
            return True

    def _mark_write(self, attempt: _Attempt) -> None:
        """Before the POST: an older copy of the database can then be told from this one."""
        try:
            self.restore.before_write()
        except (OSError, sqlite3.Error) as exc:
            self.transition(attempt.step.key, attempt.failed_status, {L.PENDING})
            raise LastWriteNotRecordedError(type(exc).__name__) from None

    def _existing(self, entry: LedgerEntry, window_sec: float) -> ExecutionResult:
        if entry.status == L.SUCCEEDED:
            return _result(entry, skipped_duplicate=True)
        if entry.status == L.PENDING:  # expired lease: its worker died mid-write
            entry = self.recover_expired(entry.key, window_sec)
            if entry.status == L.PENDING:  # leased again meanwhile: that worker writes
                raise InProgressError(f"step {entry.key.step_index} is leased by another worker")
        if entry.status == L.RECONCILING:  # reconcile only: no POST for this call
            return _result(entry, blocked=True)
        return _result(entry, blocked=True, error_code=f"WRITE_BLOCKED_{entry.status}")

    async def _send(
        self, attempt: _Attempt, window_sec: float, refused: tuple[type[BaseException], ...]
    ) -> ExecutionResult:
        step = attempt.step
        if not self.renew_lease(step.key):  # lease lost during the lookup: reconcile only
            return self._lost_lease(step.key, window_sec)
        try:
            ref = await step.action(attempt.correlation_id)
        except refused:
            self.transition(step.key, attempt.failed_status, {L.PENDING})
            raise
        except Exception as exc:  # noqa: BLE001 - sent or not is unknown (ADR-005): reconcile
            if not isinstance(exc, SENT_UNKNOWN_OUTCOME):
                log.warning("write step failed with %s: outcome unknown", type(exc).__name__)
            return _result(self.start_reconciling(step.key, window_sec))
        # A cancelled call (BaseException) keeps PENDING: lease expiry hands it to recovery.
        done = self.transition(
            step.key, L.SUCCEEDED, {L.PENDING, L.RECONCILING}, StepChange(ref=ref)
        )
        return _result(done)

    def _lost_lease(self, key: StepKey, window_sec: float) -> ExecutionResult:
        entry = self.get(key)
        assert entry is not None, "lost lease on a missing ledger step"
        if self._leased_elsewhere(entry):
            raise InProgressError(f"step {key.step_index} is leased by another worker")
        log.warning("ledger step %d lost its lease before the POST: not sent", key.step_index)
        return self._existing(entry, window_sec)

    async def execute_steps(
        self,
        steps: Sequence[LedgerStep],
        reconciler: WriteReconciler,
        refused: tuple[type[BaseException], ...] = REFUSED_BEFORE_SEND,
    ) -> MultiStepResult:
        """Run a chain of steps 0…n-1 of one idempotency key with checkpoints.

        Steps already SUCCEEDED are skipped. The first step that does not succeed
        stops the chain; when earlier steps succeeded the operation is PARTIAL_FAILURE (no
        compensation: a note cannot be un-sent) and a human is asked to decide.
        """
        _check_chain(steps)
        results: list[ExecutionResult] = []
        for step in steps:
            failed_status = L.FAILED if step.key.step_index == 0 else L.PARTIAL_FAILURE
            result = await _run_step(reconciler, step, refused, failed_status)
            results.append(result)
            if result.status != L.SUCCEEDED:
                return await self._stop(steps, results, reconciler)
        return MultiStepResult(L.SUCCEEDED, tuple(range(len(steps))), (), (), tuple(results))

    async def _stop(
        self,
        steps: Sequence[LedgerStep],
        results: list[ExecutionResult],
        reconciler: WriteReconciler,
    ) -> MultiStepResult:
        failed = results[-1]
        index = failed.key.step_index
        completed = tuple(range(index))
        not_started = tuple(range(index + 1, len(steps)))
        if index == 0:
            return MultiStepResult(failed.status, (), (0,), not_started, tuple(results))
        # First time this chain stops here: ask a human once. An AMBIGUOUS step was already
        # queued (AMBIGUOUS_WRITE_OUTCOME) by the reconciler and is withdrawn if it settles.
        if not failed.blocked and failed.status != L.AMBIGUOUS:
            await reconciler.queue_partial_failure(failed)
        status = L.PARTIAL_FAILURE
        return MultiStepResult(status, completed, (index,), not_started, tuple(results))


async def _run_step(
    reconciler: WriteReconciler,
    step: LedgerStep,
    refused: tuple[type[BaseException], ...],
    failed_status: LedgerStatus,
) -> ExecutionResult:
    # Refused (nothing sent), or the lookup before the POST failed: the ledger row is already
    # ``failed_status`` (written directly, so a later step never shows a re-leasable FAILED).
    not_sent: tuple[type[BaseException], ...] = (*refused, AdapterError)
    try:
        return await reconciler.execute(step, refused=refused, failed_status=failed_status)
    except not_sent as exc:
        code = str(getattr(exc, "code", type(exc).__name__))
        return ExecutionResult(step.key, failed_status, step.correlation_id, error_code=code)


@dataclass(frozen=True)
class _Attempt:
    """A claimed step and the correlation id stored in its ledger row."""

    step: LedgerStep
    correlation_id: str
    failed_status: LedgerStatus


def _check_chain(steps: Sequence[LedgerStep]) -> None:
    if not steps:
        raise ValueError("execute_steps needs at least one step")
    first = steps[0].key
    for index, step in enumerate(steps):
        same = (step.key.tenant_id, step.key.idempotency_key) == (
            first.tenant_id,
            first.idempotency_key,
        )
        if not same or step.key.step_index != index:
            raise ValueError("steps must share one idempotency key and be numbered 0…n-1")


def _result(entry: LedgerEntry, **flags: Any) -> ExecutionResult:
    return ExecutionResult(
        key=entry.key,
        status=entry.status,
        correlation_id=entry.correlation_id,
        external_result_ref=entry.external_result_ref,
        **flags,
    )
