"""The checks at the session start: MCP server, permission mode and the exact tool list."""

from __future__ import annotations

from .models import AgentTrace, InitInfo


def health_problem(trace: AgentTrace, tools: frozenset[str], server: str) -> str | None:
    """The health gate: the MCP server connected and all its tools listed."""
    if trace.init is None:
        return "no system/init message"
    status = {s["name"]: s["status"] for s in trace.init.mcp_servers}
    if status.get(server) != "connected":
        return f"MCP server {server!r} not connected: {status.get(server)!r}"
    listed = {t.split("__", 2)[2] for t in trace.init.tools if t.startswith(f"mcp__{server}__")}
    missing = sorted(tools - listed)
    return f"MCP tools missing: {missing}" if missing else None


def setup_problem(init: InitInfo, tools: frozenset[str], permission_mode: str) -> str | None:
    """The session must run in the requested permission mode with exactly the expected tools."""
    if init.permission_mode != permission_mode:
        return f"permission mode {init.permission_mode!r}, expected {permission_mode!r}"
    listed = set(init.tools)
    extra, missing = sorted(listed - tools), sorted(tools - listed)
    if extra or missing:
        return f"tool list differs: extra {extra}, missing {missing}"
    return None
