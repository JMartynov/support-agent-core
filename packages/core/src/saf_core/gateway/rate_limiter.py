"""Client-side rate limiting of adapter calls (T-13 FR-13-04).

- ``RateLimiter`` is the port; ``InProcessTokenBucketLimiter`` is the single-process
  implementation (a distributed one, e.g. Redis, can replace it in T-22 without touching the
  gateway).
- The token bucket holds ``requests_per_window`` tokens and refills them over ``window_sec``.
  Without a token a caller waits (backpressure, FIFO per key) up to ``max_wait_sec``; a longer wait
  fails with ``RateLimitWaitTimeoutError`` and nothing is sent.
- ``daily_quota`` counts admitted calls per UTC day; the call after the quota fails closed with
  ``DailyQuotaExceededError`` (a pause, not a retry storm).
- ``ConcurrencyGuard`` caps simultaneously running calls per key with an ``asyncio.Semaphore``.

All time comes from injectable clocks and an injectable ``sleep`` (NFR-13-01). asyncio
primitives are bound to one event loop: the lock/semaphore of a key is created for the running
loop and re-created only after that loop has stopped (e.g. sequential ``asyncio.run`` calls).
Using one limiter or guard from two event loops that run at the same time is refused with
``RuntimeError``: the cap could not hold across them. A host runs its workers on one loop.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Generic, Protocol, TypeVar, runtime_checkable

from saf_adapter_sdk import DailyQuotaExceededError, RateLimitError, RateLimitProfile

Clock = Callable[[], float]
WallClock = Callable[[], datetime]
SleepFn = Callable[[float], Awaitable[None]]
DEFAULT_MAX_WAIT_SEC = 30.0


class RateLimitWaitTimeoutError(RateLimitError):
    """Backpressure: no token would be free within ``max_wait_sec``; the call was not made."""


@runtime_checkable
class RateLimiter(Protocol):
    """Admits one call for ``key`` (an adapter/tenant) or raises a ``RateLimitError``."""

    async def acquire(self, key: str) -> None: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


P = TypeVar("P", asyncio.Lock, asyncio.Semaphore)


@dataclass
class _PerLoop(Generic[P]):
    """The asyncio primitive of the event loop that uses it; a new one only once that loop has
    stopped. A second loop running at the same time is refused (the cap would not hold)."""

    factory: Callable[[], P]
    _loop: asyncio.AbstractEventLoop | None = None
    _value: P | None = None

    def get(self) -> P:
        loop = asyncio.get_running_loop()
        if self._value is not None and self._loop is loop:
            return self._value
        if self._loop is not None and self._loop.is_running():
            raise RuntimeError("rate limiter/concurrency guard used from two running event loops")
        self._loop, self._value = loop, self.factory()
        return self._value


@dataclass
class _Bucket:
    tokens: float
    updated: float
    day: date
    used_today: int = 0
    lock: _PerLoop[asyncio.Lock] = field(default_factory=lambda: _PerLoop(asyncio.Lock))


@dataclass(frozen=True)
class LimiterTime:
    """Injected time: monotonic clock and sleep for the bucket, wall clock for the daily quota."""

    clock: Clock = time.monotonic
    sleep: SleepFn = asyncio.sleep
    wall_clock: WallClock = _utc_now


class InProcessTokenBucketLimiter:
    def __init__(
        self,
        profile: RateLimitProfile,
        timing: LimiterTime | None = None,
        max_wait_sec: float = DEFAULT_MAX_WAIT_SEC,
    ) -> None:
        self.capacity = float(profile.requests_per_window)
        self.rate = profile.requests_per_window / profile.window_sec  # tokens per second
        self.daily_quota = profile.daily_quota
        self.max_wait_sec = max_wait_sec
        self._time = timing or LimiterTime()
        self._buckets: dict[str, _Bucket] = {}

    def _bucket(self, key: str) -> _Bucket:
        bucket = self._buckets.get(key)
        if bucket is None:
            today = self._time.wall_clock().date()
            bucket = _Bucket(self.capacity, self._time.clock(), today)
            self._buckets[key] = bucket
        return bucket

    def _refill(self, bucket: _Bucket) -> None:
        now = self._time.clock()
        bucket.tokens = min(self.capacity, bucket.tokens + (now - bucket.updated) * self.rate)
        bucket.updated = now

    def _check_quota(self, bucket: _Bucket) -> None:
        if self.daily_quota is None:
            return
        now = self._time.wall_clock()
        if now.date() != bucket.day:
            bucket.day, bucket.used_today = now.date(), 0
        if bucket.used_today >= self.daily_quota:
            midnight = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC)
            retry = max((midnight - now).total_seconds(), 0.0)
            raise DailyQuotaExceededError(retry_after_sec=retry, message="daily quota exhausted")

    async def acquire(self, key: str) -> None:
        bucket = self._bucket(key)
        deadline = self._time.clock() + self.max_wait_sec
        async with bucket.lock.get():  # FIFO wait queue per key
            self._check_quota(bucket)
            await self._take_token(bucket, deadline)
            bucket.used_today += 1

    async def _take_token(self, bucket: _Bucket, deadline: float) -> None:
        while True:
            self._refill(bucket)
            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return
            wait = (1.0 - bucket.tokens) / self.rate
            if self._time.clock() + wait > deadline:
                raise RateLimitWaitTimeoutError(
                    retry_after_sec=round(wait, 3), message="rate limit backpressure timeout"
                )
            await self._time.sleep(wait)


class ConcurrencyGuard:
    """At most ``max_concurrent`` calls per key run at the same time; the rest wait."""

    def __init__(self, max_concurrent: int) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1")
        self.max_concurrent = max_concurrent
        self._semaphores: dict[str, _PerLoop[asyncio.Semaphore]] = {}

    def _semaphore(self, key: str) -> asyncio.Semaphore:
        per_loop = self._semaphores.get(key)
        if per_loop is None:
            per_loop = _PerLoop(lambda: asyncio.Semaphore(self.max_concurrent))
            self._semaphores[key] = per_loop
        return per_loop.get()

    @asynccontextmanager
    async def slot(self, key: str) -> AsyncIterator[None]:
        async with self._semaphore(key):
            yield
