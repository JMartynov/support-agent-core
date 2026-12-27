"""T-14 review round 4: regression tests (they fail on 423ccd5).

R4-1 (explicit default ports) is covered in ``test_t14_review_round3.py``. Minors here: the
single-client OpenAI-compatible block passes ``key_header``; a base URL with a query, fragment or
port 0 is refused; the kill switch sees a same-size edit within one mtime tick; every inline
credential is an auth-mode error (FR-14-01).
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from saf_core.llm_router.contracts import LLMError, LLMRequest, UnsupportedAuthModeError
from saf_core.llm_router.http import Endpoint, OpenAICompatibleClient
from saf_core.llm_router.kill_switch import OrgKillSwitch
from saf_core.llm_router.router import create_llm_client

KEY_ENV = "SAF_R4_FAKE_KEY"
REQUEST = LLMRequest(purpose="triage", system_blocks=("rules",), user_content="ticket")
ANY_OK = {
    "candidates": [{"content": {"parts": [{"text": "{}"}]}}],
    "choices": [{"message": {"content": "{}"}}],
    "content": [{"type": "text", "text": "{}"}],
    "message": {"content": "{}"},
}


@pytest.fixture(autouse=True)
def _fake_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY_ENV, "_".join(("FAKE", "r4", "api", "key", "0123456789")))


def recorder() -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=ANY_OK)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=5.0), sent


# ------------------------------------------------------------------ minors
def test_r4_single_client_openai_passes_key_header() -> None:
    http, sent = recorder()
    block = {
        "provider": "openai_compatible",
        "model": "m",
        "base_url": "https://llm-eu.example.test/v1",
        "api_key_env": KEY_ENV,
        "key_header": "api-key",
        "paid_calls": "allowed_without_limit",
    }
    client = create_llm_client(block)
    inner: Any = client._client  # type: ignore[attr-defined]  # noqa: SLF001 - wrapped client
    inner._http = http  # noqa: SLF001 - route through the recorder
    asyncio.run(client.complete(REQUEST))
    assert "api-key" in sent[0].headers and "authorization" not in sent[0].headers
    with pytest.raises(LLMError):
        create_llm_client({**block, "key_header": "x-custom"})


@pytest.mark.parametrize(
    "base",
    [
        "https://llm-eu.example.test/v1?tenant=a",
        "https://llm-eu.example.test/v1#frag",
        "https://llm-eu.example.test:0/v1",
    ],
)
def test_r4_base_url_with_query_fragment_or_port_zero_is_refused(base: str) -> None:
    with pytest.raises(LLMError):
        OpenAICompatibleClient(Endpoint(base, "m", KEY_ENV))


def test_r4_kill_switch_sees_a_same_size_edit_in_one_mtime_tick(tmp_path: Path) -> None:
    path = tmp_path / "kill_switch.yaml"
    path.write_text("default: {ai_enabled: true }\n", encoding="utf-8")
    switch = OrgKillSwitch(path, env=dict)
    assert switch.is_ai_enabled("t")
    before = path.stat()
    path.write_text("default: {ai_enabled: false}\n", encoding="utf-8")  # same size
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))  # same mtime tick
    assert path.stat().st_size == before.st_size
    assert not switch.is_ai_enabled("t")


@pytest.mark.parametrize(
    "extra",
    [{"api_key": ""}, {"api_key": "FAKE_plain_value"}, {"oauth": True}, {"oauth_token": ""}],
)
def test_r4_inline_credentials_are_an_auth_mode_error(extra: dict[str, Any]) -> None:
    single = {"provider": "anthropic", "model": "m", "api_key_env": KEY_ENV, **extra}
    with pytest.raises(UnsupportedAuthModeError):
        create_llm_client(single)
    tiered = {"tiers": {"fast": [{"provider": "anthropic", "model": "m", **extra}]}}
    with pytest.raises(UnsupportedAuthModeError):
        create_llm_client(tiered)
