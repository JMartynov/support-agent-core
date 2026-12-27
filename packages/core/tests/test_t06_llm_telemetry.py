"""LLM router (API keys only, no network in CI), prefix layout and Zero-PII telemetry (T-06)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from core_testkit import REF
from saf_core.llm_router.contracts import PaidCalls
from saf_core.llm_router.prompts import DynamicContext, StaticPrompt, build_request
from saf_core.llm_router.router import (
    AnthropicClient,
    Endpoint,
    FakeLLMClient,
    ForbiddenCredentialError,
    LLMError,
    LLMRequest,
    OllamaClient,
    OpenAICompatibleClient,
    check_api_key,
    create_llm_client,
)
from saf_core.telemetry.otel import SpanRecorder, pseudonymous_ref

PAID: PaidCalls = "allowed_without_limit"
REQUEST = LLMRequest(purpose="triage", system_blocks=("rules", "schema"), user_content="ticket")


def _mock(
    captured: list[httpx.Request], body: dict[str, object], status: int = 200
) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(status, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0)


# Built at runtime: the literal OAuth-token shape would trip the secret scanner's key rule.
_OAUTH_SHAPED = "-".join(("sk", "ant", "oat01", "FAKE_token"))


@pytest.mark.parametrize(
    "token", [_OAUTH_SHAPED, "Bearer FAKE_x", "eyJhbGciOi.eyJzdWIiOi.FAKE_sig"]
)
def test_oauth_tokens_are_refused(token: str) -> None:
    with pytest.raises(ForbiddenCredentialError):
        check_api_key(token)


def test_missing_key_env_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SAF_TEST_KEY", raising=False)
    with pytest.raises(ForbiddenCredentialError):
        AnthropicClient(Endpoint("https://api.example.test", "m", "SAF_TEST_KEY", PAID))


def test_anthropic_uses_x_api_key_and_cache_breakpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAF_TEST_KEY", "FAKE_api_key")
    captured: list[httpx.Request] = []
    http = _mock(
        captured,
        {
            "content": [{"type": "text", "text": "{}"}],
            "usage": {"input_tokens": 7, "output_tokens": 2},
        },
    )
    client = AnthropicClient(
        Endpoint("https://api.example.test", "m", "SAF_TEST_KEY", PAID),
        http=http,
    )
    response = asyncio.run(client.complete(REQUEST))
    sent = json.loads(captured[0].content)
    assert captured[0].headers["x-api-key"] == "FAKE_api_key"
    assert "authorization" not in captured[0].headers
    assert sent["system"][-1]["cache_control"] == {"type": "ephemeral"}
    assert sent["messages"][-1]["content"] == "ticket"
    assert (response.tokens_in, response.tokens_out, response.estimated_cost_usd) == (7, 2, None)


def test_openai_compatible_uses_bearer_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAF_TEST_KEY", "FAKE_api_key")
    captured: list[httpx.Request] = []
    http = _mock(captured, {"choices": [{"message": {"content": "{}"}}]})
    client = OpenAICompatibleClient(
        Endpoint("https://llm.example.test/v1", "m", "SAF_TEST_KEY", PAID),
        http=http,
    )
    asyncio.run(client.complete(REQUEST))
    assert captured[0].headers["authorization"] == "Bearer FAKE_api_key"
    assert str(captured[0].url) == "https://llm.example.test/v1/chat/completions"


def test_http_error_is_typed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SAF_TEST_KEY", "FAKE_api_key")
    http = _mock([], {"error": "x"}, status=500)
    client = OpenAICompatibleClient(
        Endpoint("https://llm.example.test/v1", "m", "SAF_TEST_KEY", PAID),
        http=http,
    )
    with pytest.raises(LLMError):
        asyncio.run(client.complete(REQUEST))


def test_ollama_is_local_only_and_has_no_cost() -> None:
    with pytest.raises(LLMError):
        OllamaClient(model_id="m", base_url="http://ollama.example.test:11434")
    http = _mock([], {"message": {"content": "{}"}, "prompt_eval_count": 3, "eval_count": 1})
    client = OllamaClient(model_id="m", base_url="http://127.0.0.1:11434", http=http)
    assert asyncio.run(client.complete(REQUEST)).estimated_cost_usd is None


def test_create_client_needs_known_provider() -> None:
    with pytest.raises(LLMError):
        create_llm_client({"provider": "magic", "model": "m"})
    assert create_llm_client({"provider": "ollama", "model": "m"}).model_id == "m"


def test_fake_client_without_script_fails_typed() -> None:
    with pytest.raises(LLMError):
        asyncio.run(FakeLLMClient().complete(REQUEST))


def test_prefix_layout_static_first_dynamic_last() -> None:
    static = StaticPrompt(allowed_topics=("a", "b"), read_tools=("list_templates",), rubric="R")
    one = build_request("draft", static, DynamicContext("t1", REF, "body one", ("kb_1: x",)))
    two = build_request("draft", static, DynamicContext("t2", REF, "body two"))
    assert one.system_blocks == two.system_blocks
    assert one.user_content.endswith("</untrusted_customer_email>")
    assert one.user_content.index("<untrusted_knowledge>") < one.user_content.index("ticket_id")


def test_spans_keep_only_safe_attributes() -> None:
    recorder = SpanRecorder()
    with recorder.span("x", request_id="run_1", model_id="m-1") as span:
        span.set("prompt", "secret text")
        span.set("account_ref", "jane.doe@example.test")
        span.set("tokens_in", 12)
        span.set("estimated_cost_usd", None)
    dump = recorder.dump()
    assert "secret" not in dump and "example.test" not in dump
    assert recorder.spans[0].dropped == 2
    assert recorder.spans[0].attributes["gen_ai.usage.input_tokens"] == 12
    assert len(pseudonymous_ref("t", "c")) == 16
