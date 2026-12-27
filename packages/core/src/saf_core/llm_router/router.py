"""LLM router (T-06 minimal port, T-14 production router).

- ``LLMRouter`` is an ``LLMClient``: each request is routed by tier (``fast`` / ``reasoning``,
  derived from the purpose unless the request names one) to an ordered chain of ``ChatUpstream``s.
- Fallback chain (FR-14-02): on 429 (``Retry-After`` honoured once per upstream within the
  request's budget), 5xx, timeout, any other model error, a local rate-limit refusal or an OPEN
  ``llm_provider_cb`` the next candidate is tried — first the backup regions of the primary model
  (prompt behaviour and cache preserved), then other models (``cache_invalidated_on_model_switch``).
  When every candidate failed, ``AIUnavailableError`` (``AI_UNAVAILABLE``) is raised and the FSM
  degrades (FR-14-06).
- ``enforce_eu_or_local_only`` (FR-14-07) is checked while the configuration loads: only hosts in
  ``eu_hosts``, loopback and ``local_hosts`` are allowed (``DataResidencyViolationError``).
- ``paid_calls`` (G-06): a model outside this computer and ``local_hosts`` is refused before each
  attempt, a fallback too, unless the setting is ``allowed_without_limit``. It is said at start.
  With ``allowed_with_daily_limit`` each attempt first reserves its worst case (``daily_limit.py``).
- Costs come from the configured ``PricingRegistry`` (``None`` for local / unpriced models).
- Zero-PII: logs carry provider, model, region and error class only — never keys or prompts.

``create_llm_client`` builds the router from an ``llm`` block with ``tiers``; the T-06 single-client
block (``provider``, ``model``, …) still yields one client behind its breaker.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, get_args
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from saf_adapter_sdk import RateLimitError

from ..gateway.circuit_breaker import CircuitBreaker, CircuitBreakerRegistry
from ..gateway.rate_limiter import RateLimiter
from .breakers import (
    DEFAULT_LLM_BREAKERS,
    LLM_POLICY,
    BreakerKey,
    CircuitBreakingLLMClient,
    LLMCircuitOpenError,
    llm_provider_breakers,
    with_breaker,
)
from .contracts import (
    AI_UNAVAILABLE,
    AIUnavailableError,
    DailyLimitNotCheckedError,
    DataResidencyViolationError,
    ForbiddenCredentialError,
    LLMClient,
    LLMError,
    LLMRequest,
    LLMResponse,
    PaidCallRefusedError,
    PaidCalls,
    Purpose,
    Tier,
    UnsupportedAuthModeError,
)
from .daily_limit import DailyLimit, ModelLimit
from .http import (
    DEFAULT_TIMEOUT,
    AnthropicClient,
    Endpoint,
    GeminiClient,
    OllamaClient,
    OpenAICompatibleClient,
    api_key_from_env,
    check_api_key,
    check_key_url,
    check_local_url,
    is_loopback,
)
from .pricing import PricingRegistry, calculate
from .prompt_layout import static_prefix_hash
from .upstreams import (
    API_KEY_MODE,
    DEFAULT_ANTHROPIC_URL,
    DEFAULT_OLLAMA_URL,
    DEFAULT_REGION,
    AnthropicMessagesUpstream,
    ChatUpstream,
    FakeLLMClient,
    GeminiVertexUpstream,
    OllamaLocalUpstream,
    OpenAICompatibleUpstream,
    UpstreamSpec,
    check_auth_mode,
)

__all__ = [
    "AI_UNAVAILABLE",
    "DEFAULT_LLM_BREAKERS",
    "DEFAULT_TIMEOUT",
    "LLM_POLICY",
    "AIUnavailableError",
    "AnthropicClient",
    "BreakerKey",
    "CircuitBreakingLLMClient",
    "DataResidencyViolationError",
    "Endpoint",
    "FakeLLMClient",
    "ForbiddenCredentialError",
    "LLMCircuitOpenError",
    "LLMClient",
    "LLMError",
    "LLMRequest",
    "LLMResponse",
    "LLMRouter",
    "PaidCallRefusedError",
    "OllamaClient",
    "OpenAICompatibleClient",
    "Purpose",
    "RouterConfig",
    "RouterOptions",
    "Tier",
    "UnsupportedAuthModeError",
    "api_key_from_env",
    "build_llm_router",
    "check_api_key",
    "check_data_residency",
    "check_key_url",
    "check_local_url",
    "create_llm_client",
    "failed_attempts",
    "llm_provider_breakers",
    "with_breaker",
]

log = logging.getLogger(__name__)
SleepFn = Callable[[float], Awaitable[None]]
DEFAULT_TIER_BY_PURPOSE: Mapping[Purpose, Tier] = {
    "investigate": "fast",
    "triage": "fast",
    "draft": "reasoning",
    "handoff": "reasoning",
}
DEFAULT_RETRY_AFTER_BUDGET_SEC = 2.0

# ------------------------------------------------------------------ configuration

ProviderName = Literal["anthropic", "openai_compatible", "gemini", "ollama"]


class UpstreamConfig(BaseModel):
    """One candidate of a tier chain. The key is read from ``api_key_env`` (never the file)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider: ProviderName
    model: str = Field(min_length=1, max_length=128)
    region: str = Field(default=DEFAULT_REGION, pattern=r"^[A-Za-z0-9_.-]{1,32}$")
    base_url: str | None = None
    api_key_env: str = ""
    auth_mode: str = "api_key"
    key_header: Literal["authorization", "api-key"] = "authorization"
    path: str | None = Field(default=None, pattern=r"^/[^/]")  # gemini: path with {model}

    def url(self) -> str:
        defaults = {"anthropic": DEFAULT_ANTHROPIC_URL, "ollama": DEFAULT_OLLAMA_URL}
        url = self.base_url or defaults.get(self.provider, "")
        if not url:
            raise LLMError(f"llm upstream {self.provider}/{self.model} needs base_url")
        return url


class RouterConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tiers: dict[Tier, list[UpstreamConfig]]
    tier_by_purpose: dict[Purpose, Tier] = Field(
        default_factory=lambda: dict(DEFAULT_TIER_BY_PURPOSE)
    )
    enforce_eu_or_local_only: bool = False
    eu_hosts: list[str] = Field(default_factory=list)
    local_hosts: list[str] = Field(default_factory=list)  # e.g. the Docker service name of Ollama
    retry_after_budget_sec: float = Field(default=DEFAULT_RETRY_AFTER_BUDGET_SEC, ge=0, le=30)
    pricing: dict[str, Any] | None = None
    paid_calls: PaidCalls = "refused"
    daily_limit: dict[str, Any] | None = None  # checked by ``daily_limit.DailyLimitConfig``


_INLINE_CREDENTIAL_KEYS = frozenset({"api_key", "access_token", "token", "bearer", "credentials"})


def _is_inline_credential(name: object) -> bool:
    lowered = str(name).lower()
    return lowered in _INLINE_CREDENTIAL_KEYS or lowered.startswith("oauth")


def _refuse_inline_keys(settings: Mapping[str, Any]) -> None:
    """Any credential in the configuration itself (``api_key`` even when empty, ``oauth*``,
    tokens) is refused as an auth-mode violation (FR-14-01, fail closed); only ``api_key_env``
    names a key. The value is never read or echoed."""
    tiers = settings.get("tiers")
    chains = tiers.values() if isinstance(tiers, Mapping) else []
    entries = [entry for chain in chains if isinstance(chain, list) for entry in chain]
    for entry in [settings, *entries]:
        if isinstance(entry, Mapping) and any(_is_inline_credential(k) for k in entry):
            raise UnsupportedAuthModeError(
                "credentials are not accepted in the config; set api_key_env to an env var name"
            )


def parse_router_config(settings: Mapping[str, Any]) -> RouterConfig:
    _refuse_inline_keys(settings)
    try:
        config = RouterConfig.model_validate(dict(settings))
    except ValidationError as exc:  # no input values in the message (they may hold secrets)
        raise LLMError(f"invalid llm router config: {exc.error_count()} error(s)") from None
    if not any(config.tiers.values()):
        raise LLMError("llm.tiers needs at least one upstream")
    return config


def _upstream_configs(config: RouterConfig) -> list[UpstreamConfig]:
    return [upstream for chain in config.tiers.values() for upstream in chain]


def check_data_residency(config: RouterConfig) -> None:
    """FR-14-07: with ``enforce_eu_or_local_only`` every upstream host must be loopback, a listed
    local host or a listed EU host; anything else stops start-up (fail closed)."""
    if not config.enforce_eu_or_local_only:
        return
    allowed = {h.lower() for h in [*config.eu_hosts, *config.local_hosts]}
    for upstream in _upstream_configs(config):
        host = (urlsplit(upstream.url()).hostname or "").lower()
        if is_loopback(host) or host in allowed:
            continue
        raise DataResidencyViolationError(
            f"llm upstream {upstream.provider}/{upstream.model} ({upstream.region}) is "
            "not an allowed EU or local endpoint"
        )


_RESIDENCY_KEYS = ("enforce_eu_or_local_only", "eu_hosts", "local_hosts")
_SINGLE_UPSTREAM_KEYS = ("provider", "model", "base_url")


def check_single_client_residency(settings: Mapping[str, Any]) -> None:
    """The same FR-14-07 check for the T-06 single-client ``llm`` block (review R1-2)."""
    if not settings.get("enforce_eu_or_local_only"):
        return
    upstream = {k: settings[k] for k in _SINGLE_UPSTREAM_KEYS if settings.get(k)}
    policy = {k: settings[k] for k in _RESIDENCY_KEYS if k in settings}
    check_data_residency(parse_router_config({**policy, "tiers": {"reasoning": [upstream]}}))


_UPSTREAMS: Mapping[str, Callable[[UpstreamSpec], ChatUpstream]] = {
    "anthropic": AnthropicMessagesUpstream,
    "gemini": GeminiVertexUpstream,
    "ollama": OllamaLocalUpstream,
    "openai_compatible": OpenAICompatibleUpstream,
}


def _say_if_refused(provider: str, endpoint: Endpoint) -> None:
    """At start, so that nobody waits for a model that is never called."""
    if endpoint.is_refused():
        log.error("%s", PaidCallRefusedError(f"{provider}/{endpoint.model_id}"))


def _open_daily_limit(
    paid_calls: PaidCalls, settings: object, pricing: PricingRegistry | None
) -> DailyLimit | None:
    """The limit is only used with its own setting. Next to ``allowed_without_limit`` it would look
    like a protection and be none."""
    if paid_calls == "allowed_with_daily_limit":
        return DailyLimit.open(settings, pricing)
    if paid_calls == "allowed_without_limit" and settings is not None:
        raise LLMError("llm.daily_limit has no effect with paid_calls: allowed_without_limit")
    return None


def _model_limit(provider: str, endpoint: Endpoint, limit: DailyLimit | None) -> ModelLimit | None:
    """The limit with the price of this model; ``None`` for a model that costs nothing."""
    if limit is None or not endpoint.is_paid():
        return None
    if provider == OllamaClient.provider:
        raise LLMError(
            f"the cloud model {endpoint.model_id} cannot be called with llm.daily_limit: the "
            "request has no upper limit for the answer"
        )
    return limit.for_model((provider, endpoint.model_id))


def build_upstream(
    cfg: UpstreamConfig,
    local_hosts: tuple[str, ...] = (),
    paid_calls: PaidCalls = "refused",
    limit: DailyLimit | None = None,
) -> ChatUpstream:
    """Build one upstream; auth mode and credentials are checked here, before any request."""
    spec = UpstreamSpec(
        model_id=cfg.model,
        base_url=cfg.url(),
        api_key_env=cfg.api_key_env,
        region=cfg.region,
        auth_mode=cfg.auth_mode,
        key_header=cfg.key_header,
        path=cfg.path or GeminiClient.DEFAULT_PATH,
        local_hosts=local_hosts,
        paid_calls=paid_calls,
    )
    spec = replace(spec, limit=_model_limit(cfg.provider, spec.endpoint(), limit))
    upstream = _UPSTREAMS[cfg.provider](spec)
    _say_if_refused(cfg.provider, spec.endpoint())
    return upstream


# ------------------------------------------------------------------ router


def _model_of(upstream: ChatUpstream) -> tuple[str, str]:
    return upstream.provider, upstream.model_id


def _same_model_first(chain: Sequence[ChatUpstream]) -> tuple[ChatUpstream, ...]:
    """Backup regions of the primary model come before any other model (stable otherwise)."""
    primary = _model_of(chain[0])
    return tuple(sorted(chain, key=lambda u: _model_of(u) != primary))


def breaker_key(upstream: ChatUpstream) -> BreakerKey:
    """(provider, model) — or (provider, ``model@region``) for a named region."""
    region = upstream.region
    model = upstream.model_id if region in ("", DEFAULT_REGION) else f"{upstream.model_id}@{region}"
    return upstream.provider, model


def _most_serious(refused: Sequence[PaidCallRefusedError]) -> PaidCallRefusedError:
    """A limit that could not be checked needs a person (ADR-014), so no other reason hides it."""
    broken = (exc for exc in refused if isinstance(exc, DailyLimitNotCheckedError))
    return next(broken, refused[0])


def failed_attempts(exc: Exception) -> int:
    """How many requests were sent in vain (G-05). An open circuit, our own rate limit and a refused
    paid call stop a request before it is sent."""
    counted = getattr(exc, "failed_attempts", None)
    if counted is not None:
        return int(counted)
    not_sent = (LLMCircuitOpenError, RateLimitError, PaidCallRefusedError)
    return 0 if isinstance(exc, not_sent) else 1


class _Attempt:
    """One request's walk along a chain: the shared ``Retry-After`` budget and what failed."""

    def __init__(self, budget_sec: float) -> None:
        self.budget = budget_sec
        self.failed = 0

    def wait_for(self, exc: LLMError) -> float | None:
        """The ``Retry-After`` of a 429 if it fits the remaining budget (it is then used up)."""
        wait = exc.retry_after if exc.status == 429 else None
        if wait is None or wait > self.budget:
            return None
        self.budget -= wait
        return wait


@dataclass(frozen=True)
class RouterOptions:
    breakers: CircuitBreakerRegistry[BreakerKey] | None = None  # default: process-wide registry
    pricing: PricingRegistry | None = None
    tier_by_purpose: Mapping[Purpose, Tier] = field(
        default_factory=lambda: dict(DEFAULT_TIER_BY_PURPOSE)
    )
    retry_after_budget_sec: float = DEFAULT_RETRY_AFTER_BUDGET_SEC
    sleep: SleepFn = asyncio.sleep
    rate_limiter: RateLimiter | None = None  # T-13 port, keyed "llm:<provider>:<model>"


class LLMRouter:
    """Tier routing + fallback chain over ``ChatUpstream``s (an ``LLMClient``)."""

    def __init__(
        self,
        tiers: Mapping[Tier, Sequence[ChatUpstream]],
        options: RouterOptions | None = None,
    ) -> None:
        self._chains = {t: _same_model_first(c) for t, c in tiers.items() if c}
        if not self._chains:
            raise LLMError("the LLM router needs at least one upstream")
        opts = options or RouterOptions()
        self._default: Tier = "reasoning" if "reasoning" in self._chains else "fast"
        # a partial mapping only overrides the purposes it names (review R2)
        self._tier_by_purpose = {**DEFAULT_TIER_BY_PURPOSE, **opts.tier_by_purpose}
        self._breakers = opts.breakers or DEFAULT_LLM_BREAKERS
        self.pricing = opts.pricing
        self.retry_after_budget_sec = opts.retry_after_budget_sec
        self.sleep = opts.sleep
        self.rate_limiter = opts.rate_limiter
        self.model_id = self._chains[self._default][0].model_id

    def chain(self, tier: Tier) -> tuple[ChatUpstream, ...]:
        """The tier's chain; a tier without upstreams uses the default tier's chain."""
        return self._chains.get(tier) or self._chains[self._default]

    def configured_models(self) -> list[tuple[str, str, str, str]]:
        """Tier, provider, model and region, in the order in which they are tried (G-05)."""
        tiers = sorted(self._chains)
        return [(t, *_model_of(u), u.region) for t in tiers for u in self._chains[t]]

    def tier_for(self, request: LLMRequest) -> Tier:
        return request.tier or self._tier_by_purpose.get(request.purpose, self._default)

    def breaker(self, upstream: ChatUpstream) -> CircuitBreaker:
        return self._breakers.get(breaker_key(upstream))

    async def complete(self, request: LLMRequest) -> LLMResponse:
        chain = self.chain(self.tier_for(request))
        attempt = _Attempt(self.retry_after_budget_sec)
        refused: list[PaidCallRefusedError] = []
        for index, upstream in enumerate(chain):
            try:
                response = await self._call(upstream, request, attempt)
            except PaidCallRefusedError as exc:
                refused.append(exc)
                continue
            except (LLMError, RateLimitError, TimeoutError) as exc:
                log.warning(
                    "llm upstream unavailable provider=%s model=%s region=%s error=%s",
                    upstream.provider,
                    upstream.model_id,
                    upstream.region,
                    type(exc).__name__,
                )
                attempt.failed += failed_attempts(exc)
                continue
            done = self._finish(response, request, chain, index)
            return done.model_copy(update={"failed_attempts": attempt.failed})
        if len(refused) == len(chain):  # nothing is broken: nothing may be called
            error = _most_serious(refused)
            error.failed_attempts = attempt.failed  # a request may have been sent before (G-05)
            raise error
        log.error(
            "all llm upstreams failed tier=%s candidates=%d", self.tier_for(request), len(chain)
        )
        unavailable = AIUnavailableError()
        unavailable.failed_attempts = attempt.failed
        raise unavailable

    async def _call(
        self, upstream: ChatUpstream, request: LLMRequest, attempt: _Attempt
    ) -> LLMResponse:
        """One upstream through its breaker; a 429 with ``Retry-After`` inside the request's
        budget is retried once on the same upstream (bounded backoff), else it fails over."""
        breaker = self.breaker(upstream)
        try:
            return await self._send(upstream, breaker, request)
        except LLMCircuitOpenError:
            raise
        except LLMError as exc:
            wait = attempt.wait_for(exc)
            if wait is None:
                raise
            attempt.failed += 1
            await self.sleep(wait)
        return await self._send(upstream, breaker, request)

    async def _send(
        self, upstream: ChatUpstream, breaker: CircuitBreaker, request: LLMRequest
    ) -> LLMResponse:
        breaker.ensure_available()  # an OPEN circuit fails fast, without using a token
        if self.rate_limiter is not None:
            key = ":".join(("llm", *breaker_key(upstream)))
            await self.rate_limiter.acquire(key)
        return await breaker.call(lambda: upstream.complete(request))

    def _finish(
        self,
        response: LLMResponse,
        request: LLMRequest,
        chain: Sequence[ChatUpstream],
        index: int,
    ) -> LLMResponse:
        upstream = chain[index]
        usage = (response.tokens_in, response.tokens_out, response.tokens_cached)
        cost = calculate(self.pricing, _model_of(upstream), usage, local=upstream.local)
        return response.model_copy(
            update={
                "provider": upstream.provider,
                "model_id": upstream.model_id,
                "region": upstream.region,
                "static_prefix_hash": static_prefix_hash(request.system_blocks),
                "fallback_used": index > 0,
                "cache_invalidated_on_model_switch": _model_of(upstream) != _model_of(chain[0]),
                "estimated_cost_usd": cost.amount if cost else None,
                "currency": cost.currency if cost else None,
                "pricing_version": cost.pricing_version if cost else None,
            }
        )


def build_llm_router(
    settings: Mapping[str, Any],
    breakers: CircuitBreakerRegistry[BreakerKey] | None = None,
) -> LLMRouter:
    """Validate the ``llm`` block (auth modes, residency, pricing) and build the router. All
    checks run before any request is made (fail closed at start-up)."""
    config = parse_router_config(settings)
    check_data_residency(config)
    pricing = PricingRegistry.from_mapping(config.pricing) if config.pricing else None
    local = tuple(config.local_hosts)
    limit = _open_daily_limit(config.paid_calls, config.daily_limit, pricing)
    tiers = {
        t: [build_upstream(u, local, config.paid_calls, limit) for u in c]
        for t, c in config.tiers.items()
    }
    options = RouterOptions(
        breakers=breakers,
        pricing=pricing,
        tier_by_purpose=config.tier_by_purpose,
        retry_after_budget_sec=config.retry_after_budget_sec,
    )
    return LLMRouter(tiers, options)


# ------------------------------------------------------------------ T-06 single client


def _paid_calls(settings: Mapping[str, Any]) -> PaidCalls:
    paid: PaidCalls = settings.get("paid_calls", "refused")
    if paid not in get_args(PaidCalls):
        raise LLMError(f"llm.paid_calls must be one of: {', '.join(get_args(PaidCalls))}")
    return paid


def _single_pricing(settings: Mapping[str, Any]) -> PricingRegistry | None:
    """The single client has no prices except for the daily limit."""
    pricing = settings.get("pricing")
    if _paid_calls(settings) != "allowed_with_daily_limit" or not pricing:
        return None
    if not isinstance(pricing, Mapping):
        raise LLMError("llm.pricing must be a mapping")
    return PricingRegistry.from_mapping(pricing)


def _endpoint(provider: str, settings: Mapping[str, Any]) -> Endpoint:
    defaults = {"anthropic": DEFAULT_ANTHROPIC_URL, "ollama": DEFAULT_OLLAMA_URL}
    model = str(settings.get("model") or "")
    url = str(settings.get("base_url") or defaults.get(provider, ""))
    if not model or not url:
        raise LLMError("llm.model and llm.base_url are required")
    paid = _paid_calls(settings)
    hosts = tuple(map(str, settings.get("local_hosts") or ()))
    endpoint = Endpoint(url, model, str(settings.get("api_key_env") or ""), paid, hosts)
    limit = _open_daily_limit(paid, settings.get("daily_limit"), _single_pricing(settings))
    return replace(endpoint, limit=_model_limit(provider, endpoint, limit))


def _ollama(endpoint: Endpoint, _settings: Mapping[str, Any]) -> OllamaClient:
    return OllamaClient(
        model_id=endpoint.model_id,
        base_url=endpoint.url,
        local_hosts=endpoint.local_hosts,
        paid_calls=endpoint.paid_calls,
    )


def _openai(endpoint: Endpoint, settings: Mapping[str, Any]) -> LLMClient:
    key_header = str(settings.get("key_header") or "authorization")  # validated by the client
    return OpenAICompatibleClient(endpoint, key_header=key_header)


def _anthropic(endpoint: Endpoint, _settings: Mapping[str, Any]) -> LLMClient:
    return AnthropicClient(endpoint)


_FACTORIES: dict[str, Callable[[Endpoint, Mapping[str, Any]], LLMClient]] = {
    "openai_compatible": _openai,
    "anthropic": _anthropic,
    "ollama": _ollama,
}


def create_llm_client(
    settings: Mapping[str, Any],
    breakers: CircuitBreakerRegistry[BreakerKey] | None = None,
) -> LLMClient:
    """Build the model client from the ``llm`` block of ``saf.yaml``: an ``LLMRouter`` when it
    has ``tiers`` (T-14), else one client (provider, model, key env, URL) guarded by its
    ``llm_provider_cb`` (``breakers``, default: the process-wide registry)."""
    if "tiers" in settings:
        return build_llm_router(settings, breakers)
    _refuse_inline_keys(settings)
    check_single_client_residency(settings)  # fail closed before the client is built
    provider = str(settings.get("provider", ""))
    check_auth_mode(str(settings.get("auth_mode") or API_KEY_MODE))
    factory = _FACTORIES.get(provider)
    if factory is None:
        raise LLMError(f"unknown llm.provider {provider!r}")
    endpoint = _endpoint(provider, settings)
    client = factory(endpoint, settings)
    _say_if_refused(provider, endpoint)
    return with_breaker(client, provider, breakers or DEFAULT_LLM_BREAKERS)
