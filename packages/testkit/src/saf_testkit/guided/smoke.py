"""Smoke tests: the MCP server of the workspace starts and offers its tools."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterable
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .. import steps
from . import computer
from .coverage import not_offered, offered_steps
from .desk import Check


async def server_tools(server: dict[str, Any], timeout: float = 60) -> dict[str, dict[str, Any]]:
    """Starts the server exactly as Claude Code does, lists its tools with their input
    schemas and reads the helpdesk."""
    parameters = StdioServerParameters(
        command=server["command"],
        args=server["args"],
        env={**os.environ, **server.get("env", {})},
    )
    async with asyncio.timeout(timeout):
        with open(os.devnull, "w") as quiet:  # noqa: ASYNC230 - the null device
            async with (
                stdio_client(parameters, errlog=quiet) as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                listed = await session.list_tools()
                answer = await session.call_tool(*steps.request(steps.COUNTS, {}))
    if answer.is_error:
        raise RuntimeError("the server cannot read the helpdesk")
    return {tool.name: dict(tool.input_schema) for tool in listed.tools}


async def server_check(server: dict[str, Any]) -> tuple[Check, frozenset[str]]:
    name = "the MCP server starts, offers its tools and reads the helpdesk"
    try:
        tools = await server_tools(server)
    except Exception as error:  # noqa: BLE001 - the type is enough, a text could hold an address
        return Check(name, False, type(error).__name__), frozenset()
    missing = not_offered(offered_steps(tools))
    return Check(name, not missing, f"missing: {', '.join(missing)}"), frozenset(tools)


async def unreadable(server: dict[str, Any], tickets: Iterable[str]) -> list[str]:
    """Opens every ticket through the MCP server, as Claude would; those that it cannot read."""
    parameters = StdioServerParameters(
        command=server["command"],
        args=server["args"],
        env={**os.environ, **server.get("env", {})},
    )
    bad = []
    with open(os.devnull, "w") as quiet:  # noqa: ASYNC230 - the null device
        async with (
            stdio_client(parameters, errlog=quiet) as (read, write),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            for ticket in tickets:
                call = steps.request(steps.HISTORY, {"ticket_id": ticket})
                answer = await session.call_tool(*call)
                history = steps.answer(steps.HISTORY, answer.structured_content or {})
                if answer.is_error or not history:
                    bad.append(ticket)
    return bad


def claude_check() -> Check:
    found = computer.find_claude()
    return Check("Claude Code is installed", found is not None, "'claude' was not found")
