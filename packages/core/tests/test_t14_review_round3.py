"""T-14 review round 3: regression tests (they fail on fa4bd77).

R3-1 (FR-14-07, TC-14-11 partners) the request URL can never leave the checked ``base_url``: a
configurable path must start with ``/``, the model id is URL-encoded in a path, and every client
asserts that its final URL has the scheme, host and port of the base URL (fail closed).
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from saf_core.llm_router.contracts import LLMClient, LLMError, LLMRequest, PaidCalls
from saf_core.llm_router.http import (
    AnthropicClient,
    Endpoint,
    GeminiClient,
    OllamaClient,
    OpenAICompatibleClient,
    join_url,
)
from saf_core.llm_router.router import build_llm_router

PAID: PaidCalls = "allowed_without_limit"
KEY_ENV = "SAF_R3_FAKE_KEY"
EU = "https://llm-eu.example.test"
REQUEST = LLMRequest(purpose="triage", system_blocks=("rules",), user_content="ticket")
#: One body that every client type can parse (each reads its own keys).
ANY_OK = {
    "candidates": [{"content": {"parts": [{"text": "{}"}]}}],
    "choices": [{"message": {"content": "{}"}}],
    "content": [{"type": "text", "text": "{}"}],
    "message": {"content": "{}"},
}


@pytest.fixture(autouse=True)
def _fake_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, "_".join(("FAKE", "r3", "api", "key", "0123456789")))


def recorder() -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=ANY_OK)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0), sent


def gemini_config(path: str, model: str = "m") -> dict[str, Any]:
    upstream = {
        "provider": "gemini",
        "model": model,
        "base_url": EU,
        "api_key_env": KEY_ENV,
        "path": path,
    }
    return {
        "enforce_eu_or_local_only": True,
        "eu_hosts": ["llm-eu.example.test"],
        "tiers": {"reasoning": [upstream]},
    }


@pytest.mark.parametrize(
    "path",
    [
        "@other.example/{model}",  # userinfo trick: the host becomes other.example
        ".other.example/v1beta/models/{model}:generateContent",  # host suffix trick
        "//other.example/{model}",
        "/v1beta/models/{model}#frag",
    ],
)
def test_r3_1_gemini_path_cannot_leave_the_eu_host(path: str) -> None:
    with pytest.raises(LLMError):
        build_llm_router(gemini_config(path))
    http, sent = recorder()
    with pytest.raises(LLMError):
        GeminiClient(Endpoint(EU, "m", KEY_ENV, PAID), http, path=path)
    assert sent == []


def test_r3_1_model_id_is_url_encoded_in_the_path() -> None:
    http, sent = recorder()
    client = GeminiClient(Endpoint(EU, "m@other.example/../x", KEY_ENV, PAID), http)
    asyncio.run(client.complete(REQUEST))
    url = sent[0].url
    assert (url.scheme, url.host, url.port) == ("https", "llm-eu.example.test", None)
    assert "m%40other.example%2F..%2Fx" in url.raw_path.decode()


@pytest.mark.parametrize(
    ("base", "path"),
    [
        (EU, "@other.example/x"),
        (EU, ".other.example/x"),
        (EU, "x"),
        ("https://user@llm-eu.example.test", "/x"),  # no userinfo in an LLM URL
    ],
)
def test_r3_1_join_url_fails_closed_when_the_origin_changes(base: str, path: str) -> None:
    with pytest.raises(LLMError):
        join_url(base, path)


def test_r3_1_join_url_keeps_scheme_host_and_port() -> None:
    assert join_url("https://llm-eu.example.test:8443/v1/", "/chat/completions") == (
        "https://llm-eu.example.test:8443/v1/chat/completions"
    )


def test_r3_1_every_client_targets_its_base_origin() -> None:
    http, sent = recorder()
    clients: list[LLMClient] = [
        OpenAICompatibleClient(Endpoint(EU + "/v1", "m@x", KEY_ENV, PAID), http),
        AnthropicClient(Endpoint(EU, "m@x", KEY_ENV, PAID), http),
        GeminiClient(Endpoint(EU, "m@x", KEY_ENV, PAID), http),
        OllamaClient(model_id="m@x", base_url="http://127.0.0.1:11434", http=http),
    ]
    for client in clients:
        asyncio.run(client.complete(REQUEST))
    hosts = [(r.url.scheme, r.url.host, r.url.port) for r in sent]
    assert hosts == [("https", "llm-eu.example.test", None)] * 3 + [("http", "127.0.0.1", 11434)]


def test_r3_1_origin_is_rechecked_per_request() -> None:
    http, sent = recorder()
    client = GeminiClient(Endpoint(EU, "m", KEY_ENV, PAID), http)
    client._url = "https://other.example/v1beta/models/m:generateContent"  # noqa: SLF001 - tamper
    with pytest.raises(LLMError):
        asyncio.run(client.complete(REQUEST))
    assert sent == []


# R4-1: an explicit default port (:443 / :80) is the same origin as none, as httpx sends it.
def test_r4_1_explicit_default_ports_work_for_every_client() -> None:
    http, sent = recorder()
    eu = "https://llm-eu.example.test:443"
    clients: list[LLMClient] = [
        OpenAICompatibleClient(Endpoint(eu + "/v1", "m", KEY_ENV, PAID), http),
        AnthropicClient(Endpoint(eu, "m", KEY_ENV, PAID), http),
        GeminiClient(Endpoint(eu, "m", KEY_ENV, PAID), http),
        OllamaClient(model_id="m", base_url="http://localhost:80", http=http),
        OllamaClient(model_id="m", base_url="http://127.0.0.1:11434", http=http),
    ]
    for client in clients:
        asyncio.run(client.complete(REQUEST))
    assert [r.url.host for r in sent] == ["llm-eu.example.test"] * 3 + ["localhost", "127.0.0.1"]


def test_r4_1_tiered_gemini_on_443_starts_under_the_eu_guard() -> None:
    upstream = {
        "provider": "gemini",
        "model": "m",
        "base_url": "https://llm-eu.example.test:443",
        "api_key_env": KEY_ENV,
    }
    config = {
        "enforce_eu_or_local_only": True,
        "eu_hosts": ["llm-eu.example.test"],
        "tiers": {"reasoning": [upstream]},
    }
    assert build_llm_router(config).model_id == "m"


def test_r4_1_a_non_default_port_is_still_its_own_origin() -> None:
    with pytest.raises(LLMError):  # :8443 vs :443 must not be treated as the same origin
        GeminiClient(
            Endpoint("https://llm-eu.example.test:8443", "m", KEY_ENV, PAID),
            path="@x/{model}",
        )
