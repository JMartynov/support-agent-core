"""Generic circuit breaker (T-13 FR-13-05): CLOSED → OPEN → HALF_OPEN → CLOSED.

- CLOSED: calls pass; failures inside a sliding ``window_sec`` are counted. ``failure_threshold``
  failures in the window open the circuit.
- OPEN: every call fails fast with ``CircuitOpenError`` (nothing is sent) until ``cooldown_sec``
  has passed.
- HALF_OPEN: at most ``half_open_probe_limit`` probe calls are let through. When all of them
  succeed the circuit closes; the first failing probe re-opens it for a new cooldown.

Which exceptions count as failures is decided by the owner (``is_failure``): the egress breaker
counts 5xx, timeouts and 429s, the LLM breaker counts model call errors. Other exceptions mean the
service answered, so they count as a success. Every exception is re-raised unchanged: the breaker
never turns an unknown write outcome into something else (ADR-005).

Instances are independent: one per adapter/tenant (``egress_adapter_cb``) and one per
(provider, model) (``llm_provider_cb``), so an LLM outage never blocks helpdesk reads. Time comes
from an injectable monotonic clock (NFR-13-01).
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable, Hashable
from dataclasses import dataclass
from enum import StrEnum
from typing import Generic, TypeVar

log = logging.getLogger(__name__)
T = TypeVar("T")
K = TypeVar("K", bound=Hashable)
Clock = Callable[[], float]
FailurePredicate = Callable[[BaseException], bool]


class CircuitState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitOpenError(Exception):
    """The circuit is OPEN (or HALF_OPEN with every probe slot taken): the call was not made."""

    code = "CIRCUIT_OPEN"

    def __init__(self, name: str, retry_after_sec: float) -> None:
        super().__init__(f"circuit {name!r} is open; retry after {retry_after_sec:.1f}s")
        self.name = name
        self.retry_after_sec = retry_after_sec


@dataclass(frozen=True)
class CircuitBreakerConfig:
    """Defaults of FR-13-05: 5 failures in 60 s open the circuit for 30 s; 2 probes."""

    failure_threshold: int = 5
    window_sec: float = 60.0
    cooldown_sec: float = 30.0
    half_open_probe_limit: int = 2

    def __post_init__(self) -> None:
        if self.failure_threshold < 1 or self.half_open_probe_limit < 1:
            raise ValueError("failure_threshold and half_open_probe_limit must be >= 1")
        if self.window_sec <= 0 or self.cooldown_sec <= 0:
            raise ValueError("window_sec and cooldown_sec must be > 0")


@dataclass(frozen=True)
class BreakerPolicy:
    """What a breaker counts as a failure and which error it raises when open."""

    is_failure: FailurePredicate
    error_type: type[CircuitOpenError] = CircuitOpenError


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        policy: BreakerPolicy,
        config: CircuitBreakerConfig | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        self.name = name
        self.config = config or CircuitBreakerConfig()
        self._policy = policy
        self._clock = clock
        self._state = CircuitState.CLOSED
        self._failures: deque[float] = deque()
        self._opened_at = 0.0
        self._probes_admitted = 0
        self._probe_successes = 0
        self._generation = 0  # bumped on every state change: late results of old calls are ignored

    # ------------------------------------------------------------------ state
    @property
    def state(self) -> CircuitState:
        if self._state == CircuitState.OPEN and self._cooldown_left() <= 0:
            self._transition(CircuitState.HALF_OPEN)
        return self._state

    def _cooldown_left(self) -> float:
        return self._opened_at + self.config.cooldown_sec - self._clock()

    def _transition(self, target: CircuitState) -> None:
        log.info("circuit %s: %s -> %s", self.name, self._state, target)
        self._state = target
        self._generation += 1
        self._probes_admitted = 0
        self._probe_successes = 0
        if target == CircuitState.OPEN:
            self._opened_at = self._clock()
        if target == CircuitState.CLOSED:
            self._failures.clear()

    def _open_error(self) -> CircuitOpenError:
        return self._policy.error_type(self.name, max(self._cooldown_left(), 0.0))

    def ensure_available(self) -> None:
        """Fail fast without taking a probe slot (used before waiting for a rate-limit token)."""
        if not self._accepts_call():
            raise self._open_error()

    def _accepts_call(self) -> bool:
        state = self.state
        if state == CircuitState.HALF_OPEN:
            return self._probes_admitted < self.config.half_open_probe_limit
        return state == CircuitState.CLOSED

    # ------------------------------------------------------------------ calls
    def _admit(self) -> tuple[int, bool]:
        """Admit one call; returns (generation, is_probe)."""
        self.ensure_available()
        probe = self._state == CircuitState.HALF_OPEN
        if probe:
            self._probes_admitted += 1
        return self._generation, probe

    async def call(self, op: Callable[[], Awaitable[T]]) -> T:
        generation, probe = self._admit()
        try:
            result = await op()
        except Exception as exc:
            self._record(generation, probe, failed=self._policy.is_failure(exc))
            raise
        except BaseException:  # cancelled: the probe slot is given back, nothing is recorded
            if probe and generation == self._generation:
                self._probes_admitted -= 1
            raise
        self._record(generation, probe, failed=False)
        return result

    def _record(self, generation: int, probe: bool, *, failed: bool) -> None:
        if generation != self._generation:
            return  # admitted under an earlier state: its result says nothing about the current one
        if probe:
            self._record_probe(failed)
        elif failed:
            self._record_failure()

    def _record_probe(self, failed: bool) -> None:
        if failed:
            self._transition(CircuitState.OPEN)
            return
        self._probe_successes += 1
        if self._probe_successes >= self.config.half_open_probe_limit:
            self._transition(CircuitState.CLOSED)

    def _record_failure(self) -> None:
        now = self._clock()
        self._failures.append(now)
        while self._failures and self._failures[0] <= now - self.config.window_sec:
            self._failures.popleft()
        if len(self._failures) >= self.config.failure_threshold:
            self._transition(CircuitState.OPEN)


class CircuitBreakerRegistry(Generic[K]):
    """One independent breaker per key (adapter/tenant, or (provider, model))."""

    def __init__(
        self,
        prefix: str,
        policy: BreakerPolicy,
        config: CircuitBreakerConfig | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        self._prefix = prefix
        self._policy = policy
        self._config = config or CircuitBreakerConfig()
        self._clock = clock
        self._breakers: dict[K, CircuitBreaker] = {}

    def get(self, key: K) -> CircuitBreaker:
        breaker = self._breakers.get(key)
        if breaker is None:
            name = f"{self._prefix}:{key}"
            breaker = CircuitBreaker(name, self._policy, self._config, self._clock)
            self._breakers[key] = breaker
        return breaker
