"""``ChatUpstream``: one (provider, model, region) endpoint the router can call (T-14).

Five thin implementations on ``httpx`` (no SDK wrappers, ADR-001):

1. ``AnthropicMessagesUpstream`` — API keys from the Anthropic Console only (``x-api-key``);
   consumer subscription / OAuth credentials (``sk-ant-oat…``, ``auth_mode: oauth`` or
   ``claude_pro_oauth``) fail closed with ``UnsupportedAuthModeError`` before any request.
2. ``OpenAICompatibleUpstream`` — direct OpenAI-compatible APIs, hosted deployments that use an
   ``api-key`` header, EU-hosted / vLLM endpoints.
3. ``GeminiVertexUpstream`` — Gemini ``generateContent`` on a configurable (regional) base URL.
4. ``OllamaLocalUpstream`` — local Ollama without credentials: never priced (cost ``None``), no
   external traffic.
5. ``FakeLLMUpstream`` — deterministic scripted upstream for CI.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import httpx

from .contracts import (
    LLMClient,
    LLMError,
    LLMRequest,
    LLMResponse,
    PaidCalls,
    UnsupportedAuthModeError,
)
from .daily_limit import ModelLimit
from .http import (
    AnthropicClient,
    Endpoint,
    GeminiClient,
    OllamaClient,
    OpenAICompatibleClient,
)
from .prompt_layout import static_prefix_hash

DEFAULT_REGION = "default"
API_KEY_MODE = "api_key"
DEFAULT_ANTHROPIC_URL = "https://api.anthropic.com"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


@runtime_checkable
class ChatUpstream(Protocol):
    provider: str
    model_id: str
    region: str
    base_url: str
    local: bool  # a local model: never priced, no external traffic

    async def complete(self, request: LLMRequest) -> LLMResponse: ...


@dataclass(frozen=True)
class UpstreamSpec:
    """Configuration of one upstream; the key is read from ``api_key_env`` (never a file)."""

    model_id: str
    base_url: str
    api_key_env: str = ""
    region: str = DEFAULT_REGION
    auth_mode: str = API_KEY_MODE
    key_header: str = "authorization"  # OpenAI-compatible: "authorization" or "api-key"
    path: str = GeminiClient.DEFAULT_PATH  # Gemini: request path with {model}
    local_hosts: tuple[str, ...] = ()  # internal hosts allowed besides loopback, never paid
    paid_calls: PaidCalls = "refused"
    limit: ModelLimit | None = None  # needed by ``allowed_with_daily_limit``

    def endpoint(self) -> Endpoint:
        return Endpoint(
            self.base_url,
            self.model_id,
            self.api_key_env,
            self.paid_calls,
            self.local_hosts,
            self.limit,
        )


def check_auth_mode(auth_mode: str) -> None:
    """Only API keys are supported; any OAuth / subscription mode is refused (fail closed)."""
    if auth_mode != API_KEY_MODE:
        raise UnsupportedAuthModeError(
            "only auth_mode 'api_key' is supported; consumer OAuth / subscription modes are refused"
        )


class _Upstream:
    """A provider client bound to its region and URL."""

    local = False

    def __init__(self, client: LLMClient, provider: str, spec: UpstreamSpec) -> None:
        self.provider, self.model_id = provider, client.model_id
        self.region, self.base_url = spec.region, spec.base_url
        self.client = client

    async def complete(self, request: LLMRequest) -> LLMResponse:
        return await self.client.complete(request)


class AnthropicMessagesUpstream(_Upstream):
    def __init__(self, spec: UpstreamSpec, http: httpx.AsyncClient | None = None) -> None:
        check_auth_mode(spec.auth_mode)  # before the key is read and before any request
        super().__init__(AnthropicClient(spec.endpoint(), http), AnthropicClient.provider, spec)


class OpenAICompatibleUpstream(_Upstream):
    def __init__(self, spec: UpstreamSpec, http: httpx.AsyncClient | None = None) -> None:
        check_auth_mode(spec.auth_mode)
        client = OpenAICompatibleClient(spec.endpoint(), http, key_header=spec.key_header)
        super().__init__(client, OpenAICompatibleClient.provider, spec)


class GeminiVertexUpstream(_Upstream):
    def __init__(self, spec: UpstreamSpec, http: httpx.AsyncClient | None = None) -> None:
        check_auth_mode(spec.auth_mode)
        client = GeminiClient(spec.endpoint(), http, path=spec.path)
        super().__init__(client, GeminiClient.provider, spec)


class OllamaLocalUpstream(_Upstream):
    local = True

    def __init__(self, spec: UpstreamSpec, http: httpx.AsyncClient | None = None) -> None:
        url, hosts = spec.base_url, spec.local_hosts
        client = OllamaClient(
            model_id=spec.model_id,
            base_url=url,
            http=http,
            local_hosts=hosts,
            paid_calls=spec.paid_calls,
        )
        super().__init__(client, OllamaClient.provider, spec)


Responder = Callable[[LLMRequest], str]
Scripted = str | LLMError


@dataclass(frozen=True)
class FakeIdentity:
    provider: str = "fake"
    model_id: str = "fake-llm"
    region: str = "test"
    local: bool = False


class FakeLLMUpstream:
    """Deterministic upstream for CI: a responder, or a script of answers and ``LLMError``s
    (raised in order; the last item repeats). Records every request it received."""

    base_url = "http://127.0.0.1:9"

    def __init__(
        self, script: Sequence[Scripted] | Responder, identity: FakeIdentity | None = None
    ) -> None:
        self.identity = identity = identity or FakeIdentity()
        self.provider, self.model_id = identity.provider, identity.model_id
        self.region, self.local = identity.region, identity.local
        self.requests: list[LLMRequest] = []
        self._responder = script if callable(script) else None
        self._script: list[Scripted] = [] if callable(script) else list(script)

    def _next(self, request: LLMRequest) -> str:
        if self._responder is not None:
            return self._responder(request)
        if not self._script:
            raise LLMError("FakeLLMUpstream has no scripted response")
        item = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        if isinstance(item, LLMError):
            raise item
        return item

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return fake_response(request, self._next(request), self.identity)


def fake_response(request: LLMRequest, text: str, identity: FakeIdentity) -> LLMResponse:
    """A fake answer with deterministic token counts (about 4 characters per token)."""
    return LLMResponse(
        text=text,
        provider=identity.provider,
        model_id=identity.model_id,
        region=identity.region,
        tokens_in=len(request.system_text + request.user_content) // 4,
        tokens_out=len(text) // 4,
        static_prefix_hash=static_prefix_hash(request.system_blocks),
    )


def http_error(status: int, retry_after: float | None = None) -> LLMError:
    """The error ``_send`` raises for an HTTP status (for scripts of ``FakeLLMUpstream``)."""
    transient = status >= 500 or status == 429
    return LLMError(
        f"LLM endpoint returned HTTP {status}",
        transient=transient,
        status=status,
        retry_after=retry_after,
    )


class FakeLLMClient:
    """Deterministic client for CI: scripted answers or a responder function; records requests.
    Cost is unknown (``None``): a fake model has no registry price (FR-14-04)."""

    def __init__(
        self, responses: Sequence[str] | Responder = (), *, model_id: str = "fake-llm"
    ) -> None:
        self.model_id = model_id
        self.requests: list[LLMRequest] = []
        self._responder = responses if callable(responses) else None
        self._script = list(responses) if not callable(responses) else []

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self._responder is not None:
            text = self._responder(request)
        elif self._script:
            text = self._script.pop(0)
        else:
            raise LLMError("FakeLLMClient has no scripted response left")
        return fake_response(request, text, FakeIdentity("fake", self.model_id, ""))
