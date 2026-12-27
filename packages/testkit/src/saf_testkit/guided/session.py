"""A fresh Claude Code session in the workspace, spoken to turn by turn (acceptance test).

It uses what the person will use: the workspace's ``.mcp.json``, its settings and its skill, and
Claude Code's own system prompt. The guards of the test kit stay: subscription only, no other MCP
server, exactly the expected tools.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import billing, policy, private_dir
from ..driver import AgentRun, Session, _user_line, cli_path
from ..models import TOOL_PREFIX, AgentTrace, ToolCall
from .workspace import REFUSED

TURN_SEC = 420


@dataclass
class Turn:
    said: str
    answer: str
    calls: list[ToolCall] = field(default_factory=list)
    problem: str = ""


class _WorkspaceSession(Session):
    def arguments(self, mcp_config: Path | None) -> list[str]:
        return [
            str(cli_path()),
            "-p",
            "--input-format=stream-json",
            "--output-format=stream-json",
            "--verbose",
            f"--model={billing.check_model(self.run.model)}",
            "--permission-mode=dontAsk",
            "--setting-sources=project",
            "--strict-mcp-config",
            "--mcp-config",
            str(self.run.cwd / ".mcp.json"),
            f"--allowedTools={TOOL_PREFIX}*,Skill",
            "--tools=Skill",
            f"--disallowedTools={','.join(REFUSED)}",
        ]


class LiveSession:
    """``async with LiveSession(...) as session: turn = await session.ask("...")``"""

    def __init__(self, workspace: Path, tools: frozenset[str], token: str, model: str) -> None:
        run = AgentRun(
            name="demo",
            prompts=[],
            config=workspace / ".mcp.json",
            cwd=workspace,
            model=model,
            max_turns=1,
            server_tools=tools,
        )
        self._events: list[dict[str, Any]] = []
        self._session = _WorkspaceSession(run, token, self._events, asyncio.Event())
        self._session.builder.expect(frozenset({"Skill", *(TOOL_PREFIX + t for t in tools)}))
        self._token = token
        self._folder = private_dir.session_folder()

    @property
    def trace(self) -> AgentTrace:
        return self._session.trace

    async def __aenter__(self) -> LiveSession:
        billing.check_environment(os.environ)
        policy.check_machine_policy()
        config = self._folder.__enter__()
        try:
            env = billing.child_env(os.environ, self._token, str(config))
            await self._session.start(env, None)
        except BaseException:
            await self.__aexit__()
            raise
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._session.end()
        self._folder.__exit__(None, None, None)

    def _problem(self) -> str:
        trace = self.trace
        if trace.stop:
            return f"{trace.stop}: {trace.stop_detail}"
        return trace.failure or ("; ".join(trace.errors[-2:]) if trace.is_error else "")

    async def ask(self, text: str) -> Turn:
        before = len(self.trace.tool_calls)
        proc = self._session.proc
        assert proc is not None and proc.stdin is not None
        proc.stdin.write(_user_line(text))
        await proc.stdin.drain()
        try:
            async with asyncio.timeout(TURN_SEC):
                await self._session._until_result()
        except TimeoutError:
            self._session.fail(f"no answer after {TURN_SEC} s")
        calls = list(self.trace.tool_calls[before:])
        return Turn(text, self.trace.final_text, calls, self._problem())
