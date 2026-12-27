"""The expected tool set is a parameter of ``AgentRun`` (more tools, or none at all).

Besides the usual session there are two kinds: an engineer whose MCP server also lists the
customer-reply tool, and a second reader without any tool, which only reads the text in its
prompt. Offline: hand-made events, and the real bundled CLI against the fake Messages API on
127.0.0.1 with a fake token.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from fake_helpdesk import install, needs_cli
from mcp import Client
from saf_core.config import load_config
from saf_mcp_server.auth import load_mcp_section
from saf_mcp_server.server import build_backend, build_server
from saf_testkit import driver, steps
from saf_testkit.fake_api import FakeApi, running
from saf_testkit.models import BASE_TOOLS
from saf_testkit.samples import FAKE_TOKEN, INIT
from saf_testkit.trace import TraceBuilder, expected_session_tools

REPLY_TOOLS = frozenset({"prepare_customer_reply"})
READER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["ok", "finding", "unsure"]}},
    "required": ["verdict"],
    "additionalProperties": False,
}


def _init(tools: list[str], servers: list[dict[str, str]] | None = None) -> dict[str, Any]:
    data = dict(INIT["data"])
    data["tools"] = tools
    if servers is not None:
        data["mcp_servers"] = servers
    return {**INIT, "data": data}


def _stop(builder: TraceBuilder, event: dict[str, Any]) -> str | None:
    builder.feed(event)
    return builder.trace.stop_detail if builder.trace.stop else None


def test_h08_more_server_tools_must_all_be_listed() -> None:
    tools = BASE_TOOLS | REPLY_TOOLS
    listed = sorted(expected_session_tools(tools))
    assert _stop(TraceBuilder("a", server_tools=tools), _init(listed)) is None
    base = sorted(expected_session_tools(BASE_TOOLS))
    missing = _stop(TraceBuilder("a", server_tools=tools), _init(base))
    assert missing is not None and "prepare_customer_reply" in missing
    extra = _stop(TraceBuilder("a"), _init(listed))  # default: the base tools exactly
    assert extra is not None and "extra" in extra


def test_h08_a_session_without_tools_has_no_server_at_all() -> None:
    none = frozenset[str]()
    assert _stop(TraceBuilder("r", server_tools=none), _init(["StructuredOutput"], [])) is None
    servers = [{"name": "saf", "status": "connected"}]
    found = _stop(TraceBuilder("r", server_tools=none), _init(["StructuredOutput"], servers))
    assert found is not None and "without tools" in found
    tool = _stop(TraceBuilder("r", server_tools=none), _init(["StructuredOutput", "Bash"], []))
    assert tool is not None and "extra" in tool


def _reader(cwd: Path, url: str | None = None) -> driver.AgentRun:
    return driver.AgentRun(
        name="second_reader",
        prompts=["Read the reply below and answer the form."],
        config=None,
        cwd=cwd,
        model="claude-opus-5-6",
        max_turns=2,
        timeout_sec=120,
        test_api_url=url,
        server_tools=frozenset(),
        system_prompt="You read one support reply and answer a fixed form.",
        answer_schema=READER_SCHEMA,
    )


def test_h08_command_without_server_has_no_mcp_config_and_own_prompt(tmp_path: Path) -> None:
    args = driver.command(_reader(tmp_path), None)
    assert "--mcp-config" not in args and not any(a.startswith("--allowedTools") for a in args)
    assert "--strict-mcp-config" in args and "--tools=" in args
    assert args[args.index("--system-prompt") + 1].startswith("You read one support reply")
    assert json.loads(args[args.index("--json-schema") + 1]) == READER_SCHEMA


def test_h08_config_and_server_tools_must_agree(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="config is required"):
        driver.AgentRun("a", ["x"], None, tmp_path, "claude-opus-5-6", 3)
    with pytest.raises(ValueError, match="not allowed without"):
        driver.AgentRun(
            "a",
            ["x"],
            tmp_path / "saf.yaml",
            tmp_path,
            "claude-opus-5-6",
            3,
            server_tools=frozenset(),
        )
    with pytest.raises(ValueError, match="need an MCP server"):
        driver.AgentRun(
            "a",
            ["x"],
            None,
            tmp_path,
            "claude-opus-5-6",
            3,
            server_tools=frozenset(),
            server_env={"MODE": "test"},
        )


@needs_cli
def test_h08_a_reader_session_runs_without_any_tool(tmp_path: Path) -> None:
    def script(number: int, _: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        if number == 1:
            block = {"type": "tool_use", "id": "toolu_1", "name": "StructuredOutput"}
            return [{**block, "input": {"verdict": "unsure"}}], "tool_use"
        return [{"type": "text", "text": "done"}], "end_turn"

    with running(FakeApi(script=script)) as api:
        trace = asyncio.run(driver.run_agent(_reader(tmp_path, api.url), FAKE_TOKEN, []))
        bodies = [json.loads(b) for b in api.bodies]
    assert trace.stop is None and trace.failure is None, trace
    assert trace.structured_output == {"verdict": "unsure"}
    assert trace.init is not None and trace.init.mcp_servers == []
    # The CLI also sends an internal "DeferredToolPlaceholder" (no tool behind it, nothing to
    # load: init lists only StructuredOutput); the model is offered no tool to act with.
    offered = {t["name"] for t in bodies[0].get("tools", [])} - {"DeferredToolPlaceholder"}
    assert offered <= {"StructuredOutput"}


def _offered(config: Path) -> set[str]:
    """The tools that the real server lists with this configuration."""

    async def ask() -> set[str]:
        loaded = load_config(config)
        server = build_server(build_backend(loaded, load_mcp_section(loaded)))
        async with Client(server) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    return asyncio.run(ask())


def test_the_expected_tools_are_those_the_server_really_offers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    helpdesk = install(tmp_path / "helpdesk")
    monkeypatch.syspath_prepend(str(helpdesk.folder))
    monkeypatch.chdir(tmp_path)
    plain, chat = helpdesk.config("plain"), helpdesk.config("chat")
    data = yaml.safe_load(chat.read_text(encoding="utf-8"))
    data["mcp"]["support_chat"] = {}
    chat.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert _offered(plain) == BASE_TOOLS
    assert _offered(chat) == BASE_TOOLS  # the chat adds parts and a kind, no tool
    del data["mcp"]["support_chat"]
    data["mcp"]["attachments"] = {"enabled": True}  # without the chat (issue #110)
    chat.write_text(yaml.safe_dump(data), encoding="utf-8")
    assert _offered(chat) == BASE_TOOLS | {steps.FILE}
