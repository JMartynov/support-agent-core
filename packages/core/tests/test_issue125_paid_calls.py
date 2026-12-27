"""G-06 (issue #125): a model that may cost money is not called unless one setting allows it."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from core_testkit import Harness, run_sync
from core_testkit import ticket as make_ticket
from saf_core.llm_router.breakers import llm_provider_breakers
from saf_core.llm_router.contracts import AIUnavailableError, LLMRequest, PaidCallRefusedError
from saf_core.llm_router.http import (
    AnthropicClient,
    Endpoint,
    GeminiClient,
    OllamaClient,
    OpenAICompatibleClient,
)
from saf_core.llm_router.router import LLMError, LLMRouter, RouterOptions, create_llm_client
from saf_core.llm_router.upstreams import (
    AnthropicMessagesUpstream,
    ChatUpstream,
    FakeLLMUpstream,
    UpstreamSpec,
    http_error,
)

KEY = "SAF_I125_FAKE_KEY"
REQUEST = LLMRequest("draft", ("rules",), "question")
REMOTE = "https://llm.example.test"
SETTING = "llm.paid_calls: allowed_without_limit"


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY, "FAKE_i125_api_key_0123456789")


class Wire:
    """Counts what would leave the computer."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(request.url.host)
        text = {"content": "hello"}
        return httpx.Response(
            200, json={"choices": [{"message": text}], "content": [{"type": "text", "text": "hi"}]}
        )


def router(*chain: ChatUpstream) -> LLMRouter:
    return LLMRouter({"reasoning": chain}, RouterOptions(breakers=llm_provider_breakers()))


def paid(wire: Wire, **extra: Any) -> ChatUpstream:
    return AnthropicMessagesUpstream(UpstreamSpec("m", REMOTE, KEY, **extra), wire.http)


@pytest.mark.parametrize("client", [AnthropicClient, GeminiClient, OpenAICompatibleClient])
def test_a_paid_model_is_refused_before_the_request(client: Any) -> None:
    wire = Wire()
    with pytest.raises(PaidCallRefusedError, match=SETTING):
        run_sync(client(Endpoint(REMOTE, "m", KEY), wire.http).complete(REQUEST))
    assert wire.sent == []


@pytest.mark.parametrize(
    ("url", "hosts"),
    [
        ("http://127.0.0.1:8000/v1", ()),
        ("http://localhost:8000/v1", ()),
        ("https://models.internal.example.test/v1", ("Models.internal.example.test",)),
    ],
)
def test_this_computer_and_listed_hosts_are_free(url: str, hosts: tuple[str, ...]) -> None:
    wire = Wire()
    endpoint = Endpoint(url, "m", KEY, local_hosts=hosts)
    answer = run_sync(OpenAICompatibleClient(endpoint, wire.http).complete(REQUEST))
    assert answer.text == "hello" and len(wire.sent) == 1


@pytest.mark.parametrize(
    "url", ["https://localhost.example.test/v1", "https://192.0.2.7/v1", "https://127.example/v1"]
)
def test_a_similar_address_is_not_local(url: str) -> None:
    assert Endpoint(url, "m", KEY, local_hosts=("example.test",)).is_refused()


@pytest.mark.parametrize("model", ["glm-4.6:cloud", "gpt-oss:120b-cloud", "Name:CLOUD"])
def test_a_cloud_model_of_a_local_program_is_paid(model: str) -> None:
    wire = Wire()
    spec = {"provider": "ollama", "model": model}
    for client in (create_llm_client(spec), OllamaClient(model_id=model, http=wire.http)):
        with pytest.raises(PaidCallRefusedError):
            run_sync(client.complete(REQUEST))
    assert wire.sent == [] and Endpoint("http://127.0.0.1:11434/v1", model).is_refused()
    allowed = OllamaClient(model_id=model, http=wire.http, paid_calls="allowed_without_limit")
    run_sync(allowed.complete(REQUEST))
    run_sync(OllamaClient(model_id="cloud-notes:7b", http=wire.http).complete(REQUEST))
    assert wire.sent == ["127.0.0.1"] * 2


def test_a_local_provider_with_a_remote_address_is_refused() -> None:
    with pytest.raises(LLMError, match="loopback or listed local host"):
        create_llm_client({"provider": "ollama", "model": "m", "base_url": REMOTE})


def test_a_fallback_to_a_paid_model_is_refused() -> None:
    wire, local = Wire(), FakeLLMUpstream([http_error(503)])
    with pytest.raises(AIUnavailableError):  # the local model is broken: a person must know
        run_sync(router(local, paid(wire)).complete(REQUEST))
    assert len(local.requests) == 1 and wire.sent == []


def test_a_refused_model_does_not_stop_a_local_one() -> None:
    wire = Wire()
    answer = run_sync(router(paid(wire), FakeLLMUpstream(["local"])).complete(REQUEST))
    assert answer.text == "local" and wire.sent == []


def test_the_setting_opens_it() -> None:
    wire = Wire()
    allowed = paid(wire, paid_calls="allowed_without_limit")
    assert run_sync(router(allowed).complete(REQUEST)).text == "hi"
    assert wire.sent == ["llm.example.test"]


SINGLE = {"provider": "anthropic", "model": "m", "base_url": REMOTE, "api_key_env": KEY}
TIERS = {"tiers": {"reasoning": [SINGLE]}}


@pytest.mark.parametrize("block", [SINGLE, TIERS])
def test_the_configuration_says_it_at_start(
    block: dict[str, Any], caplog: pytest.LogCaptureFixture
) -> None:
    client = create_llm_client(block, llm_provider_breakers())
    [said] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert SETTING in said.getMessage() and "is not called" in said.getMessage()
    with pytest.raises(PaidCallRefusedError):  # no network in this test: it would fail otherwise
        run_sync(client.complete(REQUEST))
    caplog.clear()
    create_llm_client({**block, "paid_calls": "allowed_without_limit"}, llm_provider_breakers())
    assert not caplog.records


@pytest.mark.parametrize("block", [SINGLE, TIERS])
@pytest.mark.parametrize("value", [True, "allowed", "", None])
def test_another_value_of_the_setting_is_an_error(block: dict[str, Any], value: Any) -> None:
    with pytest.raises(LLMError):
        create_llm_client({**block, "paid_calls": value})


def test_the_note_is_written_without_ai(tmp_path: Path) -> None:
    ticket = make_ticket("t1", "Cannot connect", "querySrv ENOTFOUND _db._tcp.example.test")
    wire = Wire()
    h = Harness(tmp_path, [ticket])
    h.runner.llm = router(paid(wire))
    out = h.run("t1")
    assert out.outcome == "SUCCEEDED" and wire.sent == [] and len(h.notes("t1")) == 1
    assert "paid_calls_refused" in out.flags and out.error_code == "PAID_CALLS_REFUSED"
    assert out.decision is not None and out.decision.action == "AUTO_INTERNAL_NOTE"
    assert "paid_calls_refused" in h.notes("t1")[0]
    [row] = h.rows("SELECT decision_json FROM audit_trail_decisions")
    assert '"degraded_mode": "paid_calls_refused"' in row["decision_json"].replace('":"', '": "')
