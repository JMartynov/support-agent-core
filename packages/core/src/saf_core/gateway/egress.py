"""Egress guard of the Tool Gateway (T-13 FR-13-04/05): every adapter call of a run passes
the adapter circuit breaker (``egress_adapter_cb``), the rate limiter and the concurrency cap.

Order per call: fail fast when the circuit is OPEN (no token is spent), wait for a rate-limit
token (backpressure / daily quota), wait for a concurrency slot, then make the call inside the
breaker. Only the adapter call itself is judged by the breaker; a local rate-limit refusal is not
a helpdesk failure. Errors are re-raised unchanged (an unknown write outcome stays one).
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from saf_adapter_sdk import (
    RateLimitError,
    RateLimitProfile,
    TransientNetworkError,
    WriteTimeoutUnknownOutcome,
)

from .circuit_breaker import (
    BreakerPolicy,
    CircuitBreaker,
    CircuitBreakerConfig,
    CircuitBreakerRegistry,
    CircuitOpenError,
    Clock,
)
from .errors import GatewayError
from .rate_limiter import ConcurrencyGuard, InProcessTokenBucketLimiter, LimiterTime, RateLimiter

T = TypeVar("T")

#: Adapter errors that say the helpdesk is unhealthy: 5xx/connection errors, timeouts, 429s.
EGRESS_FAILURES: tuple[type[BaseException], ...] = (
    TransientNetworkError,
    WriteTimeoutUnknownOutcome,
    RateLimitError,
    TimeoutError,
)


class EgressCircuitOpenError(CircuitOpenError, GatewayError):
    """The adapter circuit is open: the call was refused before anything was sent."""

    code = "EGRESS_CIRCUIT_OPEN"


def _egress_failure(exc: BaseException) -> bool:
    return isinstance(exc, EGRESS_FAILURES)


EGRESS_POLICY = BreakerPolicy(is_failure=_egress_failure, error_type=EgressCircuitOpenError)


def egress_adapter_breakers(
    config: CircuitBreakerConfig | None = None, clock: Clock = time.monotonic
) -> CircuitBreakerRegistry[str]:
    """``egress_adapter_cb``: one breaker per adapter/tenant key."""
    return CircuitBreakerRegistry("egress_adapter_cb", EGRESS_POLICY, config, clock)


class _Unlimited:
    async def acquire(self, key: str) -> None:
        return None


@dataclass(frozen=True)
class EgressGuard:
    """The limits of one adapter/tenant key, shared by every run of that key."""

    key: str
    limiter: RateLimiter
    concurrency: ConcurrencyGuard
    breaker: CircuitBreaker

    async def call(self, op: Callable[[], Awaitable[T]]) -> T:
        self.breaker.ensure_available()
        await self.limiter.acquire(self.key)
        async with self.concurrency.slot(self.key):
            return await self.breaker.call(op)


def unlimited_guard(key: str = "unlimited") -> EgressGuard:
    """No rate limit, no concurrency cap that matters, and a breaker that is never shared:
    the default of a ``ToolGateway`` built without guards (e.g. MCP Mode B, tests)."""
    breaker = CircuitBreaker(f"egress_adapter_cb:{key}", EGRESS_POLICY)
    return EgressGuard(key, _Unlimited(), ConcurrencyGuard(1_000_000), breaker)


@dataclass
class EgressGuards:
    """Per-key guards built from the adapter's ``rate_limit_profile``; one instance per runner
    (i.e. per adapter), keyed by tenant. ``limiter`` replaces the in-process token bucket."""

    profile: RateLimitProfile
    limiter: RateLimiter | None = None
    breakers: CircuitBreakerRegistry[str] | None = None
    timing: LimiterTime | None = None

    def __post_init__(self) -> None:
        if self.limiter is None:
            self.limiter = InProcessTokenBucketLimiter(self.profile, self.timing)
        if self.breakers is None:
            clock = self.timing.clock if self.timing else time.monotonic
            self.breakers = egress_adapter_breakers(clock=clock)
        self._concurrency = ConcurrencyGuard(self.profile.max_concurrent_requests)

    def for_key(self, key: str) -> EgressGuard:
        assert self.limiter is not None and self.breakers is not None
        return EgressGuard(key, self.limiter, self._concurrency, self.breakers.get(key))
