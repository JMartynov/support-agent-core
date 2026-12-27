"""``llm_provider_cb`` (T-13 FR-13-05): one circuit breaker per (provider, model).

One provider being OPEN never blocks another provider or the helpdesk adapter (whose breaker is
``egress_adapter_cb`` in the gateway). T-14: the router keys a regional endpoint as
(provider, ``model@region``) so one region's outage does not open the backup region's breaker.
"""

from __future__ import annotations

import time

from ..gateway.circuit_breaker import (
    BreakerPolicy,
    CircuitBreaker,
    CircuitBreakerConfig,
    CircuitBreakerRegistry,
    CircuitOpenError,
    Clock,
)
from .contracts import LLMClient, LLMError, LLMRequest, LLMResponse


class LLMCircuitOpenError(CircuitOpenError, LLMError):
    """The (provider, model) circuit is open: the model was not called."""

    code = "LLM_CIRCUIT_OPEN"


def _llm_failure(exc: BaseException) -> bool:
    """Only provider-side failures count: transient ``LLMError`` (connection error, timeout,
    5xx, 429) and a raw ``TimeoutError``."""
    if isinstance(exc, LLMError):
        return exc.transient
    return isinstance(exc, TimeoutError)


LLM_POLICY = BreakerPolicy(is_failure=_llm_failure, error_type=LLMCircuitOpenError)
BreakerKey = tuple[str, str]  # (provider, model_id)


def llm_provider_breakers(
    config: CircuitBreakerConfig | None = None, clock: Clock = time.monotonic
) -> CircuitBreakerRegistry[BreakerKey]:
    """``llm_provider_cb``: one breaker per (provider, model_id)."""
    return CircuitBreakerRegistry("llm_provider_cb", LLM_POLICY, config, clock)


#: Process-wide breakers of ``create_llm_client`` (a breaker must outlive single runs).
DEFAULT_LLM_BREAKERS = llm_provider_breakers()


class CircuitBreakingLLMClient:
    """An ``LLMClient`` whose calls pass the breaker of its (provider, model)."""

    def __init__(self, client: LLMClient, breaker: CircuitBreaker, provider: str = "") -> None:
        self.model_id = client.model_id
        self.provider = provider
        self.breaker = breaker
        self._client = client

    async def complete(self, request: LLMRequest) -> LLMResponse:
        return await self.breaker.call(lambda: self._client.complete(request))


def with_breaker(
    client: LLMClient, provider: str, breakers: CircuitBreakerRegistry[BreakerKey]
) -> CircuitBreakingLLMClient:
    return CircuitBreakingLLMClient(client, breakers.get((provider, client.model_id)), provider)
