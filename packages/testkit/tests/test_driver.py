"""Driver tests against a fake Messages API on 127.0.0.1 (no real model call, fake token).

They start the real bundled Claude Code CLI and the real MCP server, and prove that a stop ends
the session: the fake API receives no request after the session has returned.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from fake_helpdesk import Helpdesk, install, needs_cli
from saf_testkit import billing, driver
from saf_testkit.fake_api import (
    OVERAGE_ALLOWED,
    SAFE_HEADERS,
    Block,
    FakeApi,
    Script,
    running,
    say,
    tool_loop,
)
from saf_testkit.models import AgentTrace
from saf_testkit.samples import FAKE_TOKEN

#: The timeout test needs a session that has reached the API. A loaded computer can need longer than
#: the first value just to start the CLI; only then is the next one tried.
TIMEOUTS_SEC = (8.0, 30.0, 90.0)
ENDLESS = 10_000  # turns: a looping session never ends by itself before it is stopped
QUIET_SEC = 6.0  # longer than the SDK's 5 s grace period that let requests through before


@pytest.fixture(scope="module")
def helpdesk(tmp_path_factory: pytest.TempPathFactory) -> Helpdesk:
    return install(tmp_path_factory.mktemp("driver") / "helpdesk")


def _run(
    helpdesk: Helpdesk, api: FakeApi, name: str = "engineer_1", max_turns: int = 30
) -> driver.AgentRun:
    return driver.AgentRun(
        name=name,
        prompts=["Investigate the ticket.", "Once more."],
        config=helpdesk.config(name),
        server_env=helpdesk.server_env,
        cwd=helpdesk.folder,
        model="claude-opus-5-6",
        max_turns=max_turns,
        timeout_sec=120,
        test_api_url=api.url,
    )


def _session(run: driver.AgentRun, timeout: float = 120) -> tuple[AgentTrace, float]:
    """Runs one session; returns the trace and the time the session (and its process) ended."""
    timed = driver.AgentRun(**{**run.__dict__, "timeout_sec": timeout})
    trace = asyncio.run(driver.run_agent(timed, FAKE_TOKEN, []))
    return trace, time.monotonic()


def _quiet_after(api: FakeApi, ended: float) -> int:
    time.sleep(QUIET_SEC)
    return api.model_requests(after=ended)


@needs_cli
def test_h05_tc_20_paid_usage_kills_the_session_at_once(helpdesk: Helpdesk) -> None:
    with running(FakeApi(script=tool_loop, headers=dict(OVERAGE_ALLOWED))) as api:
        trace, ended = _session(_run(helpdesk, api))
        assert trace.stop == "PAID_USAGE_BLOCKED", trace
        assert api.model_requests() == 1  # the state is known after the first response only
        assert _quiet_after(api, ended) == 0


@needs_cli
def test_h05_tc_20_overage_in_use_with_is_using_overage_false_stops_at_once(
    helpdesk: Helpdesk,
) -> None:
    # seen in review: "isUsingOverage":false,"overageInUse":true with overageStatus rejected
    headers = {**SAFE_HEADERS, "anthropic-ratelimit-unified-overage-in-use": "true"}
    with running(FakeApi(script=tool_loop, headers=headers)) as api:
        trace, ended = _session(_run(helpdesk, api))
        assert trace.stop == "PAID_USAGE_BLOCKED" and "overageInUse" in trace.stop_detail
        assert trace.billing.overage_in_use and not trace.billing.using_overage
        assert api.model_requests() == 1
        assert _quiet_after(api, ended) == 0


@needs_cli
def test_h05_tc_20_a_response_from_another_model_stops_at_once(helpdesk: Helpdesk) -> None:
    with running(FakeApi(script=tool_loop, answer_model="claude-fable-5-2")) as api:
        trace, ended = _session(_run(helpdesk, api))
        assert trace.stop == "PAID_USAGE_BLOCKED" and "claude-fable-5-2" in trace.stop_detail
        assert api.model_requests() == 1
        assert _quiet_after(api, ended) == 0


@needs_cli
def test_h05_tc_23_server_secret_reaches_neither_the_model_nor_the_trace(
    helpdesk: Helpdesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = "FAKE_helpdesk_key_driver"
    folders: list[Path] = []
    original = driver.write_mcp_config

    def spy(run: driver.AgentRun, folder: Path) -> Path:
        folders.append(folder)
        path = original(run, folder)
        assert key in path.read_text("utf-8")  # the MCP server gets it from this file
        return path

    monkeypatch.setattr(driver, "write_mcp_config", spy)
    with running(FakeApi(script=say("done"))) as api:
        run = driver.AgentRun(
            **{**_run(helpdesk, api).__dict__, "server_secrets": {"FAKE_KEY": key}}
        )
        events: list[dict[str, Any]] = []
        trace = asyncio.run(driver.run_agent(run, FAKE_TOKEN, events))
    assert trace.init is not None and api.bodies, trace  # the session really ran
    assert not any(key in body for body in api.bodies)  # never in the model's view
    assert key not in json.dumps(events) and key not in trace.model_dump_json()
    assert folders and not folders[0].exists()  # the private file is gone with its folder


@needs_cli
def test_h05_tc_23_mcp_config_is_deleted_once_connected_and_not_needed_again(
    helpdesk: Helpdesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths: list[Path] = []
    original = driver.write_mcp_config

    def spy(run: driver.AgentRun, folder: Path) -> Path:
        paths.append(original(run, folder))
        return paths[-1]

    seen: list[bool] = []
    ticket = helpdesk.ticket

    def script(n: int, _: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        seen.append(paths[0].exists())  # at every model request, after init
        if n == 1:
            call = {"id": "toolu_sla", "name": "mcp__saf__read_ticket"}
            return [
                {"type": "tool_use", **call, "input": {"ticket_id": ticket, "parts": ["times"]}}
            ], "tool_use"
        return [{"type": "text", "text": "done"}], "end_turn"

    monkeypatch.setattr(driver, "write_mcp_config", spy)
    with running(FakeApi(script=script)) as api:
        run = driver.AgentRun(**{**_run(helpdesk, api).__dict__, "prompts": ["SLA?"]})
        trace = asyncio.run(driver.run_agent(run, FAKE_TOKEN, []))
    assert seen and not any(seen), seen  # gone before the first model request
    calls = trace.calls("read_ticket:times")
    assert calls and calls[0].result is not None, calls  # the MCP server still answered
    # Its answer about this ticket; the waiting minutes can be unknown (issue #111).
    assert (calls[0].result.get("ticket_id"), calls[0].is_error) == (ticket, False)


@needs_cli
def test_h05_tc_20_missing_billing_headers_block_after_the_first_response(
    helpdesk: Helpdesk,
) -> None:
    # CLI 2.1.355 then reports {"status": "allowed", "isUsingOverage": false} and nothing else:
    # overageStatus is unknown, so paid extra usage cannot be ruled out
    with running(FakeApi(script=tool_loop, headers={})) as api:
        trace, ended = _session(_run(helpdesk, api))
        assert trace.stop == "PAID_USAGE_BLOCKED", trace
        assert api.model_requests() == 1
        assert _quiet_after(api, ended) == 0


@needs_cli
def test_h05_tc_20_missing_window_is_not_verified(helpdesk: Helpdesk) -> None:
    headers = {k: v for k, v in SAFE_HEADERS.items() if "-7d-" not in k}
    with running(FakeApi(script=tool_loop, headers=headers)) as api:
        trace, ended = _session(_run(helpdesk, api))
        assert trace.stop == "BILLING_NOT_VERIFIED", trace
        assert "seven_day" in trace.stop_detail
        assert _quiet_after(api, ended) == 0


def _timed_out(helpdesk: Helpdesk, timeout: float) -> int:
    """One session that must end by the timeout, with silence after it; its model requests."""
    with running(FakeApi(script=tool_loop, delay=0.5)) as api:
        trace, ended = _session(_run(helpdesk, api, max_turns=ENDLESS), timeout=timeout)
        assert trace.stop is None and trace.failure is not None
        assert f"timeout after {timeout:.0f} s" in trace.failure
        before = api.model_requests()
        assert _quiet_after(api, ended) == 0
        return before


@needs_cli
def test_h05_tc_20_timeout_kills_the_session(helpdesk: Helpdesk) -> None:
    # ``any`` stops at the first session that was talking to the API when its timeout came
    assert any(_timed_out(helpdesk, seconds) for seconds in TIMEOUTS_SEC), (
        "no request in any session"
    )


def _answer_after_a_request_to(other: FakeApi) -> Script:
    """``tool_loop``, but the answer waits until the other session has reached its own API."""

    def script(n: int, body: dict[str, Any]) -> tuple[list[Block], str]:
        give_up = time.monotonic() + 90
        while not other.model_requests() and time.monotonic() < give_up:
            time.sleep(0.05)
        return tool_loop(n, body)

    return script


@needs_cli
def test_h05_tc_20_a_stop_ends_the_sibling_session(helpdesk: Helpdesk) -> None:
    safe_api = FakeApi(script=tool_loop, delay=0.5)
    paid_api = FakeApi(script=_answer_after_a_request_to(safe_api), headers=dict(OVERAGE_ALLOWED))
    with running(paid_api) as paid, running(safe_api) as safe:

        async def both() -> list[AgentTrace]:
            abort = asyncio.Event()
            runs = [
                driver.run_agent(_run(helpdesk, paid, "engineer_1"), FAKE_TOKEN, [], abort),
                driver.run_agent(
                    _run(helpdesk, safe, "engineer_2", ENDLESS), FAKE_TOKEN, [], abort
                ),
            ]
            return list(await asyncio.gather(*runs))

        first, second = asyncio.run(both())
        ended = time.monotonic()
        assert first.stop == "PAID_USAGE_BLOCKED"
        assert second.failure is not None and "another session" in second.failure
        assert safe.model_requests() >= 1  # it was really running
        time.sleep(QUIET_SEC)
        assert paid.model_requests(after=ended) == 0
        assert safe.model_requests(after=ended) == 0


@needs_cli
def test_h05_tc_20_unhealthy_mcp_server_stops_before_any_model_call(
    helpdesk: Helpdesk, tmp_path: Path
) -> None:
    with running(FakeApi(script=say("hi"))) as api:
        run = _run(helpdesk, api)
        broken = driver.AgentRun(**{**run.__dict__, "config": tmp_path / "missing.yaml"})
        trace, ended = _session(broken)
        assert trace.stop == "ERROR" and "health gate" in trace.stop_detail
        assert api.model_requests() == 0
        assert _quiet_after(api, ended) == 0


@needs_cli
def test_h05_tc_20_a_complete_session_ends_its_process(helpdesk: Helpdesk) -> None:
    events: list[dict[str, Any]] = []
    with running(FakeApi(script=say('{"outcome": "answered"}'))) as api:
        run = _run(helpdesk, api)
        trace = asyncio.run(driver.run_agent(run, FAKE_TOKEN, events))
        ended = time.monotonic()
        assert trace.stop is None and trace.failure is None, trace
        assert trace.init is not None and trace.init.api_key_source == "none"
        assert trace.billing.events >= 1 and not billing.run_verdict(trace.billing)
        assert [e["type"] for e in events].count("result") == 2  # both prompts answered
        assert _quiet_after(api, ended) == 0
