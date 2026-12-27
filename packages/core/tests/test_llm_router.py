"""T-14 LLM router: OAuth ban, tiering, fallback chain, 429, prefix layout, pricing, EU residency,
no heavy frameworks, Zero-PII (TC-14-01 … 05, 09 … 13). No network: ``httpx.MockTransport`` and
``FakeLLMUpstream`` only; time and sleeps are injected; keys are ``FAKE_`` values built at run time.
"""

from __future__ import annotations

import ast
import asyncio
import json
import logging
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, TypeVar

import httpx
import pytest
from core_testkit import REF, Harness, rule_based
from core_testkit import ticket as make_ticket
from saf_core.gateway.circuit_breaker import CircuitState
from saf_core.llm_router.breakers import llm_provider_breakers
from saf_core.llm_router.contracts import (
    AIUnavailableError,
    DataResidencyViolationError,
    ForbiddenCredentialError,
    LLMRequest,
    PaidCalls,
    UnsupportedAuthModeError,
)
from saf_core.llm_router.pricing import PricingRegistry, calculate
from saf_core.llm_router.prompt_layout import DynamicParts, PrefixLeakError, build_prompt
from saf_core.llm_router.router import (
    LLMRouter,
    RouterOptions,
    build_llm_router,
    create_llm_client,
)
from saf_core.llm_router.upstreams import (
    AnthropicMessagesUpstream,
    ChatUpstream,
    FakeIdentity,
    FakeLLMUpstream,
    OllamaLocalUpstream,
    OpenAICompatibleUpstream,
    UpstreamSpec,
)

PAID: PaidCalls = "allowed_without_limit"
T = TypeVar("T")
KEY_ENV = "SAF_T14_FAKE_KEY"
# Built at run time: the literal shapes would trip the secret scanner.
FAKE_KEY = "_".join(("FAKE", "t14", "api", "key", "0123456789"))
OAUTH_TOKEN = "-".join(("sk", "ant", "oat01", "FAKE_subscription_token"))
REQUEST = LLMRequest(purpose="triage", system_blocks=("rules", "schema"), user_content="ticket")
OK_CHAT = {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 10}}
OK_MESSAGES = {"content": [{"type": "text", "text": "{}"}], "usage": {"input_tokens": 9}}


def run(coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


@dataclass
class Endpoint:
    """A mock HTTP endpoint: answers with ``statuses`` in order (the last repeats)."""

    statuses: list[int]
    body: Mapping[str, Any] = field(default_factory=lambda: OK_CHAT)
    headers: Mapping[str, str] = field(default_factory=dict)
    requests: list[httpx.Request] = field(default_factory=list)

    def client(self) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            status = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
            body = self.body if status == 200 else {"error": "x"}
            return httpx.Response(status, json=body, headers=dict(self.headers))

        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0)


def openai(region: str, endpoint: Endpoint, model: str = "model-eu") -> OpenAICompatibleUpstream:
    url = f"https://llm-{region}.example.test/v1"
    spec = UpstreamSpec(model, url, KEY_ENV, region, paid_calls=PAID)
    return OpenAICompatibleUpstream(spec, endpoint.client())


def anthropic(endpoint: Endpoint) -> AnthropicMessagesUpstream:
    url = "https://llm-eu.example.test"
    spec = UpstreamSpec("model-claude", url, KEY_ENV, "eu", paid_calls=PAID)
    return AnthropicMessagesUpstream(spec, endpoint.client())


@pytest.fixture(autouse=True)
def _fake_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def router(
    chain: list[ChatUpstream], *, now: Callable[[], float] = lambda: 0.0, **kw: Any
) -> LLMRouter:
    breakers = llm_provider_breakers(clock=now)
    options = RouterOptions(breakers=breakers, sleep=kw.pop("sleep", Sleeps()), **kw)
    return LLMRouter({"reasoning": chain}, options)


# ------------------------------------------------------------------ TC-14-01
def test_tc_14_01_consumer_oauth_token_is_refused_before_any_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint = Endpoint([200], OK_MESSAGES)
    monkeypatch.setenv(KEY_ENV, OAUTH_TOKEN)
    with pytest.raises(UnsupportedAuthModeError) as caught:
        anthropic(endpoint)
    assert OAUTH_TOKEN not in str(caught.value)
    monkeypatch.setenv(KEY_ENV, FAKE_KEY)
    for mode in ("oauth", "claude_pro_oauth"):
        with pytest.raises(UnsupportedAuthModeError):
            spec = UpstreamSpec("m", "https://llm-eu.example.test", KEY_ENV, auth_mode=mode)
            AnthropicMessagesUpstream(spec, endpoint.client())
    with pytest.raises(UnsupportedAuthModeError):  # an empty key with an OAuth flag
        AnthropicMessagesUpstream(UpstreamSpec("m", "https://x.example.test", auth_mode="oauth"))
    assert endpoint.requests == []  # 0 HTTP requests


def test_tc_14_01_router_config_rejects_oauth_fail_closed() -> None:
    inline = {"tiers": {"fast": [{"provider": "anthropic", "model": "m", "api_key": OAUTH_TOKEN}]}}
    with pytest.raises(UnsupportedAuthModeError) as caught:
        create_llm_client(inline)
    assert OAUTH_TOKEN not in str(caught.value)
    mode = {"tiers": {"fast": [{"provider": "anthropic", "model": "m", "auth_mode": "oauth"}]}}
    with pytest.raises(UnsupportedAuthModeError):
        build_llm_router(mode)
    plain_key = {"provider": "anthropic", "model": "m", "api_key": FAKE_KEY}
    with pytest.raises(ForbiddenCredentialError) as caught_key:  # keys only from the environment
        create_llm_client(plain_key)
    assert FAKE_KEY not in str(caught_key.value)
    with pytest.raises(UnsupportedAuthModeError):  # the T-06 single-client block too
        create_llm_client({"provider": "anthropic", "model": "m", "auth_mode": "claude_pro_oauth"})


def test_tc_14_01_partner_console_api_key_uses_x_api_key() -> None:
    endpoint = Endpoint([200], OK_MESSAGES)
    response = run(anthropic(endpoint).complete(REQUEST))
    sent = endpoint.requests[0]
    assert sent.headers["x-api-key"] == FAKE_KEY and "authorization" not in sent.headers
    assert (response.provider, response.tokens_in) == ("anthropic", 9)


# ------------------------------------------------------------------ TC-14-02
def test_tc_14_02_tiers_route_to_different_models() -> None:
    fast = FakeLLMUpstream(["{}"], FakeIdentity("ollama", "model-small", local=True))
    reasoning = FakeLLMUpstream(["{}"], FakeIdentity("anthropic", "model-frontier"))
    options = RouterOptions(breakers=llm_provider_breakers())
    r = LLMRouter({"fast": [fast], "reasoning": [reasoning]}, options)
    triage = run(r.complete(REQUEST))
    draft = run(r.complete(LLMRequest("draft", ("rules",), "ticket")))
    forced = run(r.complete(LLMRequest("draft", ("rules",), "ticket", tier="fast")))
    assert (triage.model_id, draft.model_id, forced.model_id) == (
        "model-small",
        "model-frontier",
        "model-small",
    )
    assert (len(fast.requests), len(reasoning.requests)) == (2, 1)


def test_tc_14_02_partner_missing_tier_uses_the_configured_one() -> None:
    only = FakeLLMUpstream(["{}"], FakeIdentity(model_id="model-only"))
    r = LLMRouter({"reasoning": [only]}, RouterOptions(breakers=llm_provider_breakers()))
    assert run(r.complete(REQUEST)).model_id == "model-only"  # triage → fast → not configured


# ------------------------------------------------------------------ TC-14-03
def test_tc_14_03_same_model_failover_keeps_the_cache() -> None:
    eu, eu2 = Endpoint([503]), Endpoint([200])
    response = run(router([openai("eu", eu), openai("eu2", eu2)]).complete(REQUEST))
    assert (response.region, response.model_id) == ("eu2", "model-eu")
    assert response.fallback_used is True
    assert response.cache_invalidated_on_model_switch is False
    assert (len(eu.requests), len(eu2.requests)) == (1, 1)


def test_tc_14_03_partner_healthy_primary_is_no_fallback() -> None:
    eu, eu2 = Endpoint([200]), Endpoint([200])
    response = run(router([openai("eu", eu), openai("eu2", eu2)]).complete(REQUEST))
    assert (response.region, response.fallback_used) == ("eu", False)
    assert eu2.requests == []


# ------------------------------------------------------------------ TC-14-04
def test_tc_14_04_cross_model_failover_after_both_regions_open() -> None:
    eu, eu2, claude = Endpoint([503]), Endpoint([503]), Endpoint([200], OK_MESSAGES)
    # configured out of order: the same-model region is still tried before the other model
    r = router([openai("eu", eu), anthropic(claude), openai("eu2", eu2)])
    for _ in range(5):  # failures until both regional breakers are OPEN
        run(r.complete(REQUEST))
    assert [r.breaker(u).state for u in r.chain("reasoning")[:2]] == [CircuitState.OPEN] * 2
    sent = (len(eu.requests), len(eu2.requests))
    response = run(r.complete(REQUEST))
    assert (len(eu.requests), len(eu2.requests)) == sent == (5, 5)  # OPEN: no request
    assert (response.provider, response.model_id) == ("anthropic", "model-claude")
    assert response.fallback_used is True
    assert response.cache_invalidated_on_model_switch is True


def test_tc_14_04_partner_every_candidate_down_is_ai_unavailable() -> None:
    eu, claude = Endpoint([503]), Endpoint([500], OK_MESSAGES)
    with pytest.raises(AIUnavailableError) as caught:
        run(router([openai("eu", eu), anthropic(claude)]).complete(REQUEST))
    assert caught.value.code == "AI_UNAVAILABLE"


# ------------------------------------------------------------------ TC-14-05
def test_tc_14_05_429_retry_after_is_honoured_within_budget() -> None:
    eu = Endpoint([429, 200], headers={"Retry-After": "1"})
    eu2 = Endpoint([200])
    sleeps = Sleeps()
    response = run(router([openai("eu", eu), openai("eu2", eu2)], sleep=sleeps).complete(REQUEST))
    assert sleeps.calls == [1.0]  # bounded backoff on the mock clock, no real sleep
    assert (response.region, response.fallback_used) == ("eu", False)
    assert eu2.requests == []


def test_tc_14_05_partner_long_retry_after_switches_to_the_backup_region() -> None:
    eu = Endpoint([429], headers={"Retry-After": "60"})
    eu2 = Endpoint([200])
    sleeps = Sleeps()
    response = run(router([openai("eu", eu), openai("eu2", eu2)], sleep=sleeps).complete(REQUEST))
    assert sleeps.calls == []
    assert (response.region, response.fallback_used) == ("eu2", True)


def test_tc_14_05_partner_repeated_429_is_retried_once_only() -> None:
    eu = Endpoint([429], headers={"Retry-After": "1"})
    eu2 = Endpoint([200])
    sleeps = Sleeps()
    response = run(router([openai("eu", eu), openai("eu2", eu2)], sleep=sleeps).complete(REQUEST))
    assert (len(eu.requests), sleeps.calls, response.region) == (2, [1.0], "eu2")


# ------------------------------------------------------------------ TC-14-09
def test_tc_14_09_prefix_hash_is_stable_and_dynamic_part_is_last() -> None:
    static = ("Rules: answer with JSON.", '{"type": "object"}', "Allowed topics: a, b")
    one = build_prompt(
        static, DynamicParts(REF, "ticket-000001", "Mail from jane.doe@example.test")
    )
    later = REF + timedelta(hours=5)
    two = build_prompt(static, DynamicParts(later, "ticket-000002", "Other mail, other body"))
    assert one.static_prefix_hash == two.static_prefix_hash
    assert one.static_prefix.encode() == two.static_prefix.encode()
    for layout, body in ((one, "jane.doe@example.test"), (two, "Other mail")):
        assert body not in layout.static_prefix
        assert layout.dynamic_tail.endswith("</untrusted_customer_email>")
        assert layout.dynamic_tail.index("ref_time") < layout.dynamic_tail.index(body)
    assert REF.isoformat() not in one.static_prefix


def test_tc_14_09_partner_per_ticket_data_in_the_prefix_is_refused() -> None:
    dynamic = DynamicParts(REF, "ticket-000001", "body", sensitive_values=("Jane Doe",))
    leaks = [
        f"as of {REF.isoformat()}",
        "see ticket-000001",
        "mail support@example.test",
        "Jane Doe",
    ]
    for leak in leaks:
        with pytest.raises(PrefixLeakError) as caught:
            build_prompt(("rules", leak), dynamic)
        assert "Jane" not in str(caught.value) and "example.test" not in str(caught.value)


# ------------------------------------------------------------------ TC-14-10 (unit)
PRICING = {
    "pricing_version": "test-2026-12",
    "currency": "EUR",
    # placeholder rates for the test only (not real prices)
    "models": {
        "openai_compatible/model-eu": {
            "input_per_1m": "2.0",
            "output_per_1m": "8.0",
            "cached_input_per_1m": "0.5",
        }
    },
}


def test_tc_14_10_paid_model_has_amount_currency_and_version() -> None:
    registry = PricingRegistry.from_mapping(PRICING)
    cost = calculate(registry, ("openai_compatible", "model-eu"), (1000, 500, 2000))
    assert cost is not None
    assert (cost.amount, cost.currency, cost.pricing_version) == (0.007, "EUR", "test-2026-12")


def test_tc_14_10_partner_local_and_unknown_models_are_none() -> None:
    registry = PricingRegistry.from_mapping(PRICING)
    assert calculate(registry, ("openai_compatible", "model-eu"), (1, 1, 0), local=True) is None
    assert calculate(registry, ("anthropic", "not-in-registry"), (1000, 1000, 0)) is None
    assert calculate(None, ("openai_compatible", "model-eu"), (1000, 1000, 0)) is None
    ollama_http = Endpoint([200], {"message": {"content": "{}"}, "prompt_eval_count": 3})
    spec = UpstreamSpec("model-local", "http://127.0.0.1:11434")
    ollama = OllamaLocalUpstream(spec, ollama_http.client())
    r = router([ollama], pricing=registry)
    response = run(r.complete(REQUEST))
    assert (response.estimated_cost_usd, response.currency, response.pricing_version) == (
        None,
        None,
        None,
    )


# ------------------------------------------------------------------ TC-14-11
def _eu_config(url: str, provider: str = "openai_compatible") -> dict[str, Any]:
    upstream = {"provider": provider, "model": "m", "base_url": url, "api_key_env": KEY_ENV}
    return {
        "enforce_eu_or_local_only": True,
        "eu_hosts": ["llm-eu.example.test"],
        "local_hosts": ["ollama"],
        "tiers": {"reasoning": [upstream]},
    }


def test_tc_14_11_non_eu_url_blocks_start_up() -> None:
    with pytest.raises(DataResidencyViolationError):
        build_llm_router(_eu_config("https://api.openai.com/v1"))
    anthropic_default = _eu_config("")
    anthropic_default["tiers"]["reasoning"][0] = {"provider": "anthropic", "model": "m"}
    with pytest.raises(DataResidencyViolationError):  # the built-in default is not EU-listed
        build_llm_router(anthropic_default)


def test_tc_14_11_partner_eu_and_local_endpoints_pass() -> None:
    assert build_llm_router(_eu_config("https://llm-eu.example.test/v1")).model_id == "m"
    for url in ("http://127.0.0.1:11434", "http://localhost:11434", "http://ollama:11434"):
        assert build_llm_router(_eu_config(url, "ollama")).model_id == "m"
    off = {**_eu_config("https://api.openai.com/v1"), "enforce_eu_or_local_only": False}
    assert build_llm_router(off).model_id == "m"  # the guard is opt-in


# ------------------------------------------------------------------ TC-14-12
FORBIDDEN_IMPORTS = (
    "langchain",
    "litellm",
    "crewai",
    "llama_index",
    "autogen",
    "openai",
    "anthropic",
)


def imported_modules(path: Path) -> list[str]:
    """Absolute imports of a module (relative imports stay inside the package)."""
    names: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            names.append(node.module or "")
    return names


def test_tc_14_12_llm_router_imports_no_heavy_framework() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "saf_core" / "llm_router"
    modules = sorted(root.glob("*.py"))
    found = [
        f"{path.name}:{name}"
        for path in modules
        for name in imported_modules(path)
        if name.split(".")[0] in FORBIDDEN_IMPORTS
    ]
    assert len(modules) >= 8 and "httpx" in imported_modules(root / "http.py")
    assert found == []


# ------------------------------------------------------------------ TC-14-13
EMAIL = "jane.doe@example.test"
MARKER_LINE = "FAKE_customer_phrase_4711"


def test_tc_14_13_no_key_prompt_or_email_in_logs_and_spans(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    failing, answering = Endpoint([503]), Endpoint([200])
    llm = router([openai("eu", failing), openai("eu2", answering)])
    body = f"querySrv ENOTFOUND. Contact me at {EMAIL}. {MARKER_LINE}"
    h = Harness(tmp_path, [make_ticket("t_pii", "SRV lookup fails", body)], rule_based())
    h.runner.llm = llm
    with caplog.at_level(logging.DEBUG):
        out = h.run("t_pii")
    assert out.llm_calls >= 1 and answering.requests  # the model was called (after failover)
    sent = b"".join(r.content for r in answering.requests).decode()
    assert MARKER_LINE in sent and EMAIL not in sent  # PII is stripped before the prompt
    llm_spans = [s for s in h.recorder.spans if s.name == "saf.llm"]
    assert llm_spans and llm_spans[0].attributes["saf.llm.fallback_used"] is True
    text = caplog.text + "\n" + h.recorder.dump()
    for leak in (FAKE_KEY, EMAIL, MARKER_LINE, "querySrv", "Rules", "untrusted_customer_email"):
        assert leak not in text, leak
    assert "provider=openai_compatible" in caplog.text  # the failover is logged by label


def test_tc_14_13_partner_http_errors_carry_no_key_or_body() -> None:
    eu = Endpoint([401])
    with pytest.raises(AIUnavailableError):
        run(router([openai("eu", eu)]).complete(REQUEST))
    try:
        run(openai("eu", Endpoint([401])).complete(REQUEST))
    except Exception as exc:  # noqa: BLE001 - inspect the message
        assert FAKE_KEY not in str(exc) and "ticket" not in str(exc)
    assert json.loads(eu.requests[0].content)["messages"][1]["content"] == "ticket"
