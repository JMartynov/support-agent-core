"""Contracts of the LLM layer (T-06, extended by T-14): request, response, client port, errors.

``LLMResponse`` follows T-14 section 5. Amounts are estimates in ``currency`` (the column is called
``estimated_cost_usd`` for historical reasons; no exchange rates are applied). The response carries
IDs, counts and hashes only — never the prompt.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

Purpose = Literal["investigate", "triage", "draft", "handoff"]
#: T-14 model tiering: ``fast`` (triage, cheap/local models) and ``reasoning`` (frontier models).
Tier = Literal["fast", "reasoning"]
AI_UNAVAILABLE = "AI_UNAVAILABLE"
#: G-06: ``llm.paid_calls``. Paid calls are refused unless the owner decides otherwise.
PaidCalls = Literal["refused", "allowed_with_daily_limit", "allowed_without_limit"]
PAID_CALLS_REFUSED = "PAID_CALLS_REFUSED"
DAILY_LIMIT_REACHED = "DAILY_LIMIT_REACHED"
DAILY_LIMIT_NOT_CHECKED = "DAILY_LIMIT_NOT_CHECKED"


class LLMError(Exception):
    """The model call failed (network, HTTP status or response shape).

    ``transient`` marks a provider-side failure that says the provider is unhealthy: a
    connection error or timeout, HTTP 5xx or 429. Only those count for ``llm_provider_cb``; a
    4xx, an unparsable answer or a configuration error is our request's problem (T-13 R1-3).
    ``retry_after`` is the provider's ``Retry-After`` hint in seconds (429/503), if it sent one.
    ``failed_attempts``: set by the router, which may have tried several models (G-05).
    """

    failed_attempts: int | None = None

    def __init__(
        self,
        message: str = "",
        *,
        transient: bool = False,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.transient = transient
        self.status = status
        self.retry_after = retry_after


class ForbiddenCredentialError(LLMError):
    """A consumer OAuth token (or a missing key) was configured instead of an API key."""


class UnsupportedAuthModeError(ForbiddenCredentialError):
    """FR-14-01: a consumer subscription / OAuth credential or auth mode (fail closed)."""

    code = "UNSUPPORTED_AUTH_MODE"


class DataResidencyViolationError(LLMError):
    """FR-14-07: ``enforce_eu_or_local_only`` is on and an upstream is not an allowed EU or
    local endpoint. Raised while the configuration is loaded, before any request."""

    code = "DATA_RESIDENCY_VIOLATION"


class PaidCallRefusedError(LLMError):
    """G-06: the model is neither on this computer nor on a listed local host, or it is a cloud
    model of Ollama, so a call may cost money. Nothing was sent."""

    code = PAID_CALLS_REFUSED

    def __init__(self, model: str) -> None:
        super().__init__(
            f"The model {model} is not called: it is a cloud model, or it is not on this computer "
            "or a host in llm.local_hosts. A call may cost money, and paid calls are blocked. "
            "Notes are written without AI. Only the setting llm.paid_calls: "
            "allowed_without_limit opens it."
        )


class DailyLimitReachedError(PaidCallRefusedError):
    """The worst case of this call no longer fits the money of the day. Nothing was sent."""

    code = DAILY_LIMIT_REACHED

    def __init__(self, model: str, day: str) -> None:
        LLMError.__init__(
            self,
            f"The model {model} is not called: the rest of llm.daily_limit for {day} (UTC) does "
            "not cover the highest possible cost of the call. Notes are written without AI.",
        )


class DailyLimitNotCheckedError(PaidCallRefusedError):
    """It is not known whether the call fits the money of the day. Nothing was sent."""

    code = DAILY_LIMIT_NOT_CHECKED

    def __init__(self, reason: str) -> None:
        LLMError.__init__(
            self, f"The model is not called: llm.daily_limit cannot be checked, because {reason}."
        )


class AIUnavailableError(LLMError):
    """FR-14-06: every upstream of the chain failed or its breaker is OPEN."""

    code = AI_UNAVAILABLE

    def __init__(self, message: str = "all LLM upstreams failed or are open") -> None:
        super().__init__(message, transient=True)


@dataclass(frozen=True)
class LLMRequest:
    purpose: Purpose
    system_blocks: tuple[str, ...]  # static prefix: identical across tickets
    user_content: str  # dynamic part: evidence, ref_time, ticket_id, untrusted body (last)
    hints: Mapping[str, Any] = field(default_factory=dict)  # structured, never sent over HTTP
    max_tokens: int = 800
    tier: Tier | None = None  # None: the router derives it from ``purpose``
    tenant_id: str | None = None  # whose daily limit pays; never sent over HTTP

    @property
    def system_text(self) -> str:
        return "\n\n".join(self.system_blocks)


class LLMResponse(BaseModel):
    """T-14 section 5 (``latency_ms`` kept from T-06). ``provider``, ``region`` and
    ``static_prefix_hash`` default to empty for single clients outside the router."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    provider: str = ""
    model_id: str
    region: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    estimated_cost_usd: float | None = None
    currency: str | None = None
    pricing_version: str | None = None
    fallback_used: bool = False
    failed_attempts: int = 0  # before this answer: sent, but not answered (G-05)
    cache_invalidated_on_model_switch: bool = False
    static_prefix_hash: str = ""
    latency_ms: int = 0


@runtime_checkable
class LLMClient(Protocol):
    model_id: str

    async def complete(self, request: LLMRequest) -> LLMResponse: ...
