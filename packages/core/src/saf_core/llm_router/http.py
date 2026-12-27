"""Thin ``httpx`` clients for the LLM providers (T-06, extended by T-14; no SDK wrappers, ADR-001).

- Credentials are API keys only (``Authorization: Bearer`` / ``api-key`` for OpenAI-compatible
  endpoints, ``x-api-key`` for Anthropic, ``x-goog-api-key`` for Gemini) or a local Ollama URL.
  Consumer OAuth tokens are refused with ``UnsupportedAuthModeError`` (FR-14-01).
- Keys are read from the environment variable named in the configuration, never from files, and
  never appear in errors, logs or spans.
- Every HTTP call has an explicit timeout; no retries here (the router owns the policy).
- Usage is normalised: ``tokens_in`` = uncached input tokens, ``tokens_cached`` = input tokens
  served from the provider's prompt cache, ``tokens_out`` = output tokens.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass, replace
from ipaddress import ip_address
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from .contracts import (
    ForbiddenCredentialError,
    LLMError,
    LLMRequest,
    LLMResponse,
    PaidCallRefusedError,
    PaidCalls,
    UnsupportedAuthModeError,
)
from .daily_limit import Billed, ModelLimit, Reservation, billed, token_count
from .prompt_layout import static_prefix_hash

DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
#: A ``Retry-After`` above this is ignored (treated as "no hint"); the router has its own budget.
MAX_RETRY_AFTER_SEC = 300.0
_OAUTH_MARKERS = ("sk-ant-oat", "oauth")


# ------------------------------------------------------------------ credentials


def api_key_from_env(env_name: str) -> str:
    """Read an API key from the named environment variable and refuse OAuth tokens."""
    value = os.environ.get(env_name, "").strip() if env_name else ""
    if not value:
        raise ForbiddenCredentialError(f"environment variable {env_name or '<unset>'} is not set")
    check_api_key(value)
    return value


def check_api_key(value: str) -> None:
    """Consumer subscription / OAuth tokens and JWTs are refused (fail closed, FR-14-01)."""
    lowered = value.lower()
    if any(marker in lowered for marker in _OAUTH_MARKERS) or lowered.startswith("bearer "):
        raise UnsupportedAuthModeError("OAuth tokens are not accepted; configure an API key")
    if value.count(".") == 2 and value.startswith("eyJ"):
        raise UnsupportedAuthModeError("JWT/OAuth tokens are not accepted; configure an API key")


def check_key_url(url: str) -> str:
    """API keys only travel over TLS; plain http is allowed for a loopback host only."""
    parts = urlsplit(url)
    secure = parts.scheme == "https" and bool(parts.hostname)
    local = parts.scheme == "http" and is_loopback(parts.hostname or "")
    if not (secure or local):
        raise LLMError("an API key is only sent over https (or http to a loopback host)")
    return url


def check_local_url(url: str, local_hosts: tuple[str, ...] = ()) -> str:
    """Ollama must run locally: http(s) on a loopback host or an explicitly listed internal host
    (e.g. a Docker service name) only (no SSRF)."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    allowed = is_local(host, local_hosts)
    if parts.scheme not in ("http", "https") or not allowed:
        raise LLMError("the Ollama URL must point to a loopback or listed local host")
    return url


Origin = tuple[str, str, int | None]
_DEFAULT_PORTS = {"http": 80, "https": 443}


def check_base_url(url: str) -> str:
    """A base URL is scheme, host, optional port and path only: a query string, a fragment or
    port 0 is refused (fail closed; the request path is appended to it)."""
    if "?" in url or "#" in url:
        raise LLMError("an LLM base URL must not contain a query string or fragment")
    origin, _user = _urllib_origin(url)
    if origin[2] == 0:
        raise LLMError("an LLM base URL must not use port 0")
    return url


def _urllib_origin(url: str) -> tuple[Origin, bool]:
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        raise LLMError("the LLM URL is not valid") from None
    scheme = parts.scheme.lower()
    if port == _DEFAULT_PORTS.get(scheme):
        port = None  # as httpx normalises it: ``:443`` on https is the same origin as none
    origin = (scheme, (parts.hostname or "").lower(), port)
    return origin, parts.username is not None


def _httpx_origin(url: str) -> tuple[Origin, bool]:
    try:
        sent = httpx.URL(url)
    except httpx.InvalidURL:
        raise LLMError("the LLM URL is not valid") from None
    return (sent.scheme, sent.host, sent.port), bool(sent.userinfo)


def _origin(url: str) -> Origin:
    """(scheme, host, port) as both ``urllib`` and ``httpx`` (the sender) parse the URL; a URL
    with userinfo or a disagreement between the two parsers is refused."""
    origin, user = _urllib_origin(url)
    sent, sent_user = _httpx_origin(url)
    if user or sent_user:
        raise LLMError("an LLM URL must not contain user information")
    if sent != origin:
        raise LLMError("the LLM URL is ambiguous")
    return origin


def ensure_same_origin(base_url: str, url: str) -> str:
    """Fail closed unless ``url`` has the scheme, host and port of the checked ``base_url``
    (FR-14-07: the residency and TLS checks look at the base URL)."""
    if _origin(url) != _origin(base_url):
        raise LLMError("the LLM request URL leaves the configured base URL")
    return url


def _absolute_path(path: str) -> bool:
    """A single leading ``/``, no query, fragment or backslash."""
    single_slash = path.startswith("/") and not path.startswith("//")
    return single_slash and not any(c in path for c in "?#\\")


def join_url(base_url: str, path: str) -> str:
    """``base_url`` + an absolute ``path`` (``/…``, no ``//``, query or fragment), same origin."""
    if not _absolute_path(path):
        raise LLMError("an LLM URL path must start with a single / and have no query or fragment")
    return ensure_same_origin(base_url, base_url.rstrip("/") + path)


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


def is_local(host: str, local_hosts: tuple[str, ...]) -> bool:
    return is_loopback(host) or host.lower() in {h.lower() for h in local_hosts}


# ------------------------------------------------------------------ transport


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds from ``Retry-After`` (delta-seconds form only; an HTTP date counts as no hint)."""
    raw = response.headers.get("retry-after", "").strip()
    try:
        seconds = float(raw)
    except ValueError:
        return None
    return seconds if 0 <= seconds <= MAX_RETRY_AFTER_SEC else None


async def _send(
    http: httpx.AsyncClient, url: str, payload: Mapping[str, Any], headers: Mapping[str, str]
) -> httpx.Response:
    try:
        response = await http.post(url, json=payload, headers=dict(headers))
    except httpx.HTTPError as exc:  # connection errors and timeouts
        raise LLMError(f"LLM request failed: {type(exc).__name__}", transient=True) from None
    status = response.status_code
    if status >= 400:
        transient = status >= 500 or status == 429
        raise LLMError(
            f"LLM endpoint returned HTTP {status}",
            transient=transient,
            status=status,
            retry_after=_retry_after(response),
        )
    return response


def _json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        raise LLMError("LLM endpoint returned no JSON") from None
    if not isinstance(data, dict):
        raise LLMError("LLM endpoint returned an unexpected body")
    return data


async def post_json(
    http: httpx.AsyncClient, url: str, payload: Mapping[str, Any], headers: Mapping[str, str]
) -> tuple[dict[str, Any], int]:
    started = time.perf_counter()
    data = _json_object(await _send(http, url, payload, headers))
    return data, int((time.perf_counter() - started) * 1000)


def _int(mapping: Mapping[str, Any], key: str) -> int:
    try:
        return max(int(mapping.get(key) or 0), 0)
    except (TypeError, ValueError):
        return 0


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


@dataclass(frozen=True)
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    latency_ms: int = 0


def is_cloud_model(model_id: str) -> bool:
    """Ollama's names of models that run on its own servers: "name:cloud", "name:size-cloud"."""
    return model_id.strip().lower().endswith((":cloud", "-cloud"))


@dataclass(frozen=True)
class Endpoint:
    """Where and as which model to call; the key is read from ``api_key_env`` (never a file)."""

    url: str
    model_id: str
    api_key_env: str = ""
    paid_calls: PaidCalls = "refused"
    local_hosts: tuple[str, ...] = ()
    limit: ModelLimit | None = None

    def is_paid(self) -> bool:
        """G-06: everything outside this computer and the listed hosts counts as paid, and so does
        a model that a local Ollama only passes on to its cloud."""
        host = urlsplit(self.url).hostname or ""
        return not is_local(host, self.local_hosts) or is_cloud_model(self.model_id)

    def is_refused(self) -> bool:
        """A paid model, unless a setting opens it. The one with a limit needs that limit here."""
        if not self.is_paid() or self.paid_calls == "allowed_without_limit":
            return False
        return self.paid_calls != "allowed_with_daily_limit" or self.limit is None

    async def reserve(self, request: LLMRequest, payload: Mapping[str, Any]) -> Reservation | None:
        """The worst case of this one request, taken from the money of the day before it is sent;
        ``None`` for a free model and without a limit."""
        if self.limit is None or not self.is_paid():
            return None
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8", "surrogatepass")
        return await self.limit.reserve(request, len(body))


def _response(client: _BaseClient, request: LLMRequest, text: str, usage: Usage) -> LLMResponse:
    return LLMResponse(
        text=text,
        provider=client.provider,
        model_id=client.model_id,
        tokens_in=usage.tokens_in,
        tokens_out=usage.tokens_out,
        tokens_cached=usage.tokens_cached,
        estimated_cost_usd=None,  # the router prices the answer (pricing.py)
        static_prefix_hash=static_prefix_hash(request.system_blocks),
        latency_ms=usage.latency_ms,
    )


@dataclass(frozen=True)
class _Answer:
    data: dict[str, Any]
    latency: int
    reservation: Reservation | None

    async def settle(self, usage: Billed | None) -> None:
        """Called only for an answer that could be read; otherwise the reservation stays."""
        if self.reservation is not None:
            await self.reservation.settle(usage)


class _BaseClient:
    provider = ""
    model_id = ""
    _base = ""
    _url = ""
    _endpoint: Endpoint
    _http: httpx.AsyncClient

    def _bind(self, base_url: str, path: str) -> None:
        """The request URL is ``base_url`` + ``path``, checked to keep the base's origin."""
        self._base = check_base_url(base_url)
        self._url = join_url(base_url, path)

    def _target(self) -> str:
        """The request URL, re-checked against the base origin before every request."""
        if self._endpoint.is_refused():
            raise PaidCallRefusedError(f"{self.provider}/{self.model_id}")
        return ensure_same_origin(self._base, self._url)

    async def _exchange(
        self, request: LLMRequest, payload: Mapping[str, Any], headers: Mapping[str, str]
    ) -> _Answer:
        """The only way to the network: check, reserve, send."""
        url = self._target()
        reservation = await self._endpoint.reserve(request, payload)
        return _Answer(*await post_json(self._http, url, payload, headers), reservation)


class _KeyedClient(_BaseClient):
    """Shared set-up of the API-key clients: TLS/loopback check on the base URL, the key from
    the environment, the request URL bound to the base origin."""

    def __init__(
        self, endpoint: Endpoint, path: str, http: httpx.AsyncClient | None = None
    ) -> None:
        self.model_id = endpoint.model_id
        self._endpoint = endpoint
        self._bind(check_key_url(endpoint.url), path)
        self._key = api_key_from_env(endpoint.api_key_env)
        self._http = http or httpx.AsyncClient(timeout=DEFAULT_TIMEOUT)


class OpenAICompatibleClient(_KeyedClient):
    """``POST {base}/chat/completions`` with ``Authorization: Bearer <api key>`` (or the
    ``api-key`` header some hosted deployments use). ``Endpoint.url`` is the base URL."""

    provider = "openai_compatible"

    def __init__(
        self,
        endpoint: Endpoint,
        http: httpx.AsyncClient | None = None,
        *,
        key_header: str = "authorization",
    ) -> None:
        super().__init__(endpoint, "/chat/completions", http)
        if key_header not in ("authorization", "api-key"):
            raise LLMError("key_header must be 'authorization' or 'api-key'")
        self._key_header = key_header

    def _headers(self) -> dict[str, str]:
        if self._key_header == "api-key":
            return {"api-key": self._key}
        return {"Authorization": f"Bearer {self._key}"}

    async def complete(self, request: LLMRequest) -> LLMResponse:
        payload = {
            "model": self.model_id,
            "max_tokens": request.max_tokens,
            "messages": [
                {"role": "system", "content": request.system_text},
                {"role": "user", "content": request.user_content},
            ],
        }
        answer = await self._exchange(request, payload, self._headers())
        data, latency = answer.data, answer.latency
        try:
            text = str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError):
            raise LLMError("unexpected chat completion shape") from None
        usage = _mapping(data.get("usage"))
        cached = _int(_mapping(usage.get("prompt_tokens_details")), "cached_tokens")
        prompt = _int(usage, "prompt_tokens")
        counts = Usage(max(prompt - cached, 0), _int(usage, "completion_tokens"), cached)
        await answer.settle(_openai_billed(usage))
        return _response(self, request, text, replace(counts, latency_ms=latency))


def _output_with_hidden(prompt: int | None, output: int | None, total: int | None) -> int | None:
    """Some providers count reasoning only in the total; it is billed as output."""
    if prompt is None or output is None or total is None:
        return None
    return max(output, total - prompt)


def _openai_billed(usage: Mapping[str, Any]) -> Billed | None:
    prompt = token_count(usage, "prompt_tokens")
    output = _output_with_hidden(
        prompt, token_count(usage, "completion_tokens"), token_count(usage, "total_tokens")
    )
    cached = token_count(_mapping(usage.get("prompt_tokens_details")), "cached_tokens")
    return billed(prompt, output, cached)


def _anthropic_billed(usage: Mapping[str, Any]) -> Billed | None:
    plain = token_count(usage, "input_tokens")
    cached = token_count(usage, "cache_read_input_tokens")
    written = token_count(usage, "cache_creation_input_tokens")
    if "input_tokens" not in usage or plain is None or cached is None or written is None:
        return None
    return billed(plain + cached + written, token_count(usage, "output_tokens"), cached, written)


def _gemini_billed(usage: Mapping[str, Any]) -> Billed | None:
    prompt = token_count(usage, "promptTokenCount")
    answer = token_count(usage, "candidatesTokenCount")
    thoughts = token_count(usage, "thoughtsTokenCount")
    if answer is None or thoughts is None:
        return None
    output = _output_with_hidden(prompt, answer + thoughts, token_count(usage, "totalTokenCount"))
    return billed(prompt, output, token_count(usage, "cachedContentTokenCount"))


class AnthropicClient(_KeyedClient):
    """Messages API with ``x-api-key``; the static system blocks carry a cache breakpoint.

    ``Endpoint.url`` is the API base, e.g. ``https://api.anthropic.com``.
    """

    provider = "anthropic"
    API_VERSION = "2023-06-01"

    def __init__(self, endpoint: Endpoint, http: httpx.AsyncClient | None = None) -> None:
        super().__init__(endpoint, "/v1/messages", http)

    def _system(self, request: LLMRequest) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = [{"type": "text", "text": b} for b in request.system_blocks]
        if blocks:
            blocks[-1]["cache_control"] = {"type": "ephemeral"}
        return blocks

    async def complete(self, request: LLMRequest) -> LLMResponse:
        payload = {
            "model": self.model_id,
            "max_tokens": request.max_tokens,
            "system": self._system(request),
            "messages": [{"role": "user", "content": request.user_content}],
        }
        headers = {"x-api-key": self._key, "anthropic-version": self.API_VERSION}
        answer = await self._exchange(request, payload, headers)
        data, latency = answer.data, answer.latency
        content = data.get("content") or []
        texts = [_mapping(c).get("text", "") for c in content if _mapping(c).get("type") == "text"]
        if not texts:
            raise LLMError("unexpected messages response shape")
        usage = _mapping(data.get("usage"))
        tokens_in = _int(usage, "input_tokens") + _int(usage, "cache_creation_input_tokens")
        counts = Usage(
            tokens_in, _int(usage, "output_tokens"), _int(usage, "cache_read_input_tokens")
        )
        await answer.settle(_anthropic_billed(usage))
        return _response(self, request, "".join(texts), replace(counts, latency_ms=latency))


class GeminiClient(_KeyedClient):
    """Gemini ``generateContent`` with ``x-goog-api-key``. ``Endpoint.url`` is the API base (a
    regional endpoint where required); ``path`` is configurable and ``{model}`` is filled in."""

    provider = "gemini"
    DEFAULT_PATH = "/v1beta/models/{model}:generateContent"

    def __init__(
        self,
        endpoint: Endpoint,
        http: httpx.AsyncClient | None = None,
        *,
        path: str = DEFAULT_PATH,
    ) -> None:
        if "{model}" not in path:
            raise LLMError("the Gemini path must contain {model}")
        model = quote(endpoint.model_id, safe="")  # no "/", "@", "?" … from the model id
        super().__init__(endpoint, path.replace("{model}", model), http)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        payload = {
            "systemInstruction": {"parts": [{"text": b} for b in request.system_blocks]},
            "contents": [{"role": "user", "parts": [{"text": request.user_content}]}],
            "generationConfig": {"maxOutputTokens": request.max_tokens},
        }
        answer = await self._exchange(request, payload, {"x-goog-api-key": self._key})
        data, latency = answer.data, answer.latency
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(str(_mapping(p).get("text", "")) for p in parts)
        except (KeyError, IndexError, TypeError):
            raise LLMError("unexpected generateContent shape") from None
        usage = _mapping(data.get("usageMetadata"))
        cached = _int(usage, "cachedContentTokenCount")
        prompt = _int(usage, "promptTokenCount")
        counts = Usage(max(prompt - cached, 0), _int(usage, "candidatesTokenCount"), cached)
        await answer.settle(_gemini_billed(usage))
        return _response(self, request, text, replace(counts, latency_ms=latency))


class OllamaClient(_BaseClient):
    """Local Ollama ``/api/chat`` (no key, no cost: ``estimated_cost_usd=None``). No external
    traffic, except for a cloud model, which ``paid_calls`` must allow."""

    provider = "ollama"

    def __init__(
        self,
        *,
        model_id: str,
        base_url: str = "http://127.0.0.1:11434",
        http: httpx.AsyncClient | None = None,
        local_hosts: tuple[str, ...] = (),
        paid_calls: PaidCalls = "refused",
    ) -> None:
        self.model_id = model_id
        self._endpoint = Endpoint(base_url, model_id, "", paid_calls, local_hosts)
        self._bind(check_local_url(base_url, local_hosts), "/api/chat")
        self._http = http or httpx.AsyncClient(timeout=DEFAULT_TIMEOUT)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        payload = {
            "model": self.model_id,
            "stream": False,
            "messages": [
                {"role": "system", "content": request.system_text},
                {"role": "user", "content": request.user_content},
            ],
        }
        answer = await self._exchange(request, payload, {})
        data, latency = answer.data, answer.latency
        message = _mapping(data.get("message"))
        counts = Usage(_int(data, "prompt_eval_count"), _int(data, "eval_count"))
        return _response(
            self, request, str(message.get("content", "")), replace(counts, latency_ms=latency)
        )
