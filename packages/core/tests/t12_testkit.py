"""Shared helpers for the T-12 reliability tests: a fake clock with an instant ``sleep`` and a
scripted remote write/lookup pair (NFR-12-01: 180-300 s windows run in milliseconds)."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, TypeVar

from saf_adapter_sdk import ValidationAdapterError, WriteTimeoutUnknownOutcome
from saf_core.reliability import (
    ExecutionLedger,
    HumanReviewRequest,
    LedgerStep,
    ReconcileSettings,
    StepKey,
    WriteReconciler,
    payload_hash,
)
from saf_storage_sqlite import Database, init_db

T = TypeVar("T")
T0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
TENANT = "tenant_t12"


def run(coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


@dataclass
class FakeClock:
    now: datetime = T0
    sleeps: list[float] = field(default_factory=list)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.advance(seconds)


@dataclass
class Remote:
    """A helpdesk stand-in: ``post`` either stores the note or raises a scripted error;
    ``lookup`` finds the stored note (optionally only from the n-th lookup on; the ledger's
    check before the POST is lookup 1). With ``per_cid`` a note is found only by the
    correlation id it was posted with."""

    fail_with: Exception | None = None
    store_before_failing: bool = False
    visible_from_lookup: int = 1
    per_cid: bool = False
    posts: int = 0
    lookups: int = 0
    stored: str | None = None
    by_cid: dict[str, str] = field(default_factory=dict)
    lookup_errors: list[Exception] = field(default_factory=list)
    looked_up: list[str] = field(default_factory=list)
    posted_with: list[str] = field(default_factory=list)

    def _store(self, correlation_id: str) -> str:
        self.stored = f"note_{self.posts}"
        self.by_cid[correlation_id] = self.stored
        return self.stored

    async def post(self, correlation_id: str = "") -> str:
        self.posts += 1
        self.posted_with.append(correlation_id)
        if self.fail_with is not None:
            if self.store_before_failing:
                self._store(correlation_id)
            raise self.fail_with
        return self._store(correlation_id)

    async def lookup(self, correlation_id: str) -> str | None:
        self.lookups += 1
        self.looked_up.append(correlation_id)
        if self.lookup_errors and self.posts:  # errors start once the write was sent
            raise self.lookup_errors.pop(0)
        if self.lookups < self.visible_from_lookup:
            return None
        return self.by_cid.get(correlation_id) if self.per_cid else self.stored


@dataclass
class Queue:
    requests: list[HumanReviewRequest] = field(default_factory=list)
    withdrawn: list[HumanReviewRequest] = field(default_factory=list)

    async def queue_for_human_approval(self, request: HumanReviewRequest) -> None:
        self.requests.append(request)

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        self.withdrawn.append(request)


def make_db(tmp_path: Path) -> Database:
    return init_db(tmp_path / "t12.db", fs_type_detector=lambda _p: "ext4")


def key(step_index: int = 0, idem: str = "k1", tenant: str = TENANT) -> StepKey:
    return StepKey(tenant, idem, step_index)


def step(remote: Remote, step_index: int = 0, body: str = "note body", **kw: str) -> LedgerStep:
    return LedgerStep(
        key=key(step_index, kw.get("idem", "k1")),
        payload_hash=payload_hash({"action_type": "internal_note", "body": body}),
        correlation_id=kw.get("correlation_id", f"saf-corr-{step_index}"),
        action=remote.post,
        lookup=remote.lookup,
    )


def timeout() -> WriteTimeoutUnknownOutcome:
    return WriteTimeoutUnknownOutcome("emulated write timeout")


def rejected() -> ValidationAdapterError:
    return ValidationAdapterError("422 rejected before mutation")


@dataclass
class Rig:
    db: Database
    clock: FakeClock
    ledger: ExecutionLedger
    queue: Queue

    def reconciler(
        self,
        hard_abort: bool = False,
        window: int = 300,
        backoff: Sequence[float] = (15, 45, 120, 300),
    ) -> WriteReconciler:
        settings = ReconcileSettings(window, hard_abort, tuple(backoff))
        return WriteReconciler(
            self.ledger, settings, human_queue=self.queue, sleep_fn=self.clock.sleep
        )

    def status(self, step_index: int = 0, idem: str = "k1") -> str | None:
        entry = self.ledger.get(key(step_index, idem))
        return None if entry is None else str(entry.status)


def rig(tmp_path: Path, owner: str = "worker-a", lease_sec: float = 120.0) -> Rig:
    db = make_db(tmp_path)
    clock = FakeClock()
    ledger = ExecutionLedger(db, clock=clock, lease_sec=lease_sec, owner=owner)
    return Rig(db, clock, ledger, Queue())
