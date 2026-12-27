"""Turns the Claude session's event stream into an :class:`AgentTrace`.

Events are plain JSON objects (events.py converts the CLI's stream-json lines, keeping only what
grading and the billing guards need), so recorded event logs replay offline without a model.

Event shapes::

    {"type": "system", "subtype": "init", "data": {"apiKeySource", "model", "permissionMode",
                                                    "mcp_servers", "tools"}}
    {"type": "assistant", "id": <model response id>, "content": [{"type": "text", "text"} |
                 {"type": "tool_use", "id", "name", "input"}], "error": str | None}
    {"type": "user", "content": [{"type": "tool_result", "tool_use_id", "content", "is_error"}]}
    {"type": "rate_limit_event", "rate_limit_info": {<raw camelCase fields of the CLI>}}
    {"type": "result", "subtype", "is_error", "num_turns", "total_cost_usd", "result",
     "structured_output", "errors", "api_error_status"}
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from . import billing as guards
from .health import health_problem, setup_problem
from .models import (
    BASE_TOOLS,
    PERMISSION_MODE,
    SERVER,
    SYNTHETIC_MODEL,
    TOOL_PREFIX,
    AgentTrace,
    InitInfo,
    ToolCall,
)
from .steps import OLD_BASE_TOOLS

TEXT_CAP = 4000
#: AssistantMessage.error values that mean "out of subscription usage", not a test failure.
LIMIT_ERRORS = frozenset({"rate_limit", "billing_error"})
SECRET_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}")


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return SECRET_RE.sub("[REDACTED]", text)


def short_name(name: str) -> str:
    return name[len(TOOL_PREFIX) :] if name.startswith(TOOL_PREFIX) else name


def result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [p.get("text", "") for p in content if isinstance(p, Mapping)]
        return "\n".join(str(p) for p in parts)
    return "" if content is None else json.dumps(content)


def _json_object(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class TraceBuilder:
    """Feeds events one by one; ``stop`` is set as soon as the run must end."""

    def __init__(
        self,
        agent: str,
        model: str | None = None,
        *,
        server_tools: frozenset[str] | None = None,
    ) -> None:
        """``server_tools``: exactly the MCP tools the session must list (``None``: the
        tools that every server has; empty: a session without an MCP server)."""
        self.trace = AgentTrace(agent=agent)
        self._server_tools = BASE_TOOLS if server_tools is None else server_tools
        self._session_tools = expected_session_tools(self._server_tools)
        self._model = model
        self._by_id: dict[str, ToolCall] = {}
        self._texts: list[str] = []
        self._responses: set[str] = set()

    def expect(self, session_tools: frozenset[str]) -> None:
        """Exactly these tools, with their full names, instead of the usual ones."""
        self._session_tools = session_tools

    @property
    def stop(self) -> str | None:
        return self.trace.stop

    def _halt(self, status: str, detail: str) -> None:
        if self.trace.stop is None:
            self.trace.stop, self.trace.stop_detail = status, detail

    def feed(self, event: Mapping[str, Any]) -> None:
        """One event; after a stop nothing more is read (the driver ends the session there)."""
        if self.trace.stop is not None:
            return
        handler = {
            "system": self._system,
            "assistant": self._assistant,
            "user": self._user,
            "rate_limit_event": self._rate_limit_event,
            "result": self._result,
        }.get(str(event.get("type")))
        if handler is not None:
            handler(event)

    def _system(self, event: Mapping[str, Any]) -> None:
        if event.get("subtype") == "init":
            self._init(event.get("data") or {})

    def _rate_limit_event(self, event: Mapping[str, Any]) -> None:
        self._rate_limit(event.get("rate_limit_info") or {})

    def _init(self, data: Mapping[str, Any]) -> None:
        servers = [
            {"name": str(s.get("name")), "status": str(s.get("status"))}
            for s in data.get("mcp_servers") or []
            if isinstance(s, Mapping)
        ]
        init = InitInfo(
            model=data.get("model"),
            api_key_source=data.get("apiKeySource"),
            permission_mode=data.get("permissionMode"),
            mcp_servers=servers,
            tools=[str(t) for t in data.get("tools") or []],
        )
        self.trace.init = init
        problem = guards.init_problem(init, self._model)
        if problem is not None:
            self._halt("PAID_USAGE_BLOCKED", problem)
        unhealthy = self._health(init)
        if unhealthy is not None:
            self._halt("ERROR", f"health gate: {unhealthy}")
        wrong = setup_problem(init, self._session_tools, PERMISSION_MODE)
        if wrong is not None:
            self._halt("ERROR", f"session setup: {wrong}")

    def _health(self, init: InitInfo) -> str | None:
        """With tools: the MCP server is connected and lists them. Without: no server at all."""
        if self._server_tools:
            return health_problem(self.trace, self._server_tools, SERVER)
        names = sorted(s["name"] for s in init.mcp_servers)
        return f"MCP servers in a session without tools: {names}" if names else None

    def _response(self, response_id: object) -> None:
        """A model response; by the second one the subscription state must be verified."""
        self._responses.add(str(response_id) if response_id else f"#{len(self._responses)}")
        self.trace.responses = len(self._responses)
        if len(self._responses) < 2:
            return
        unverified = guards.unverified_problem(self.trace.billing)
        if unverified is not None:
            self._halt("BILLING_NOT_VERIFIED", f"before the second model response: {unverified}")

    def _model_problem(self, model: object) -> str | None:
        """Every model response must come from the requested model (missing: not verified)."""
        if self._model is None or model in (self._model, SYNTHETIC_MODEL):
            return None
        return f"a response came from model {model!r}, not the requested {self._model!r}"

    def _assistant(self, event: Mapping[str, Any]) -> None:
        wrong_model = self._model_problem(event.get("model"))
        if wrong_model is not None:
            self._halt("PAID_USAGE_BLOCKED", wrong_model)
            return
        self._response(event.get("id"))
        error = event.get("error")
        if error in LIMIT_ERRORS:
            self._halt("LIMIT_REACHED", f"assistant error: {error}")
        elif error:
            self.trace.errors.append(f"assistant error: {error}")
        for block in event.get("content") or []:
            self._assistant_block(block)

    def _assistant_block(self, block: Mapping[str, Any]) -> None:
        if block.get("type") == "tool_use":
            call = ToolCall(
                id=str(block.get("id")),
                name=short_name(str(block.get("name"))),
                input=dict(block.get("input") or {}),
            )
            self._by_id[call.id] = call
            self.trace.tool_calls.append(call)
        elif block.get("type") == "text" and block.get("text"):
            self._texts.append(str(block["text"]))

    def _user(self, event: Mapping[str, Any]) -> None:
        for block in event.get("content") or []:
            if block.get("type") != "tool_result":
                continue
            call = self._by_id.get(str(block.get("tool_use_id")))
            if call is None:
                continue
            text = result_text(block.get("content"))
            call.is_error = bool(block.get("is_error"))
            # Next to a picture stand its marks: then the first line is the object.
            call.result = _json_object(text) or _json_object(text.partition("\n")[0])
            call.text = text[:TEXT_CAP]

    def _rate_limit(self, info: Mapping[str, Any]) -> None:
        self.trace.billing = guards.update_billing(self.trace.billing, info)
        problem = guards.paid_usage_problem(self.trace.billing)
        if problem is not None:
            self._halt("PAID_USAGE_BLOCKED", problem)
        elif self.trace.billing.status == "rejected":
            self._halt("LIMIT_REACHED", "the subscription usage limit is reached")

    def _result(self, event: Mapping[str, Any]) -> None:
        trace = self.trace
        trace.result_subtype = event.get("subtype")
        trace.is_error = bool(event.get("is_error"))
        trace.num_turns = int(event.get("num_turns") or 0)
        # total_cost_usd is the session's running total (an estimate, not a charge)
        cost = event.get("total_cost_usd")
        trace.cost_estimate_usd = float(cost) if isinstance(cost, int | float) else None
        output = event.get("structured_output")
        trace.structured_output = output if isinstance(output, dict) else None
        final = event.get("result")
        trace.final_text = str(final) if final else "\n".join(self._texts[-1:])
        trace.errors += [str(e) for e in event.get("errors") or []]
        if event.get("api_error_status") == 429:
            self._halt("LIMIT_REACHED", "API error 429 (usage limit)")


def expected_session_tools(server_tools: frozenset[str]) -> frozenset[str]:
    """What the CLI lists: the structured answer and exactly the server's tools."""
    return frozenset({"StructuredOutput", *(TOOL_PREFIX + t for t in server_tools)})


def build_trace(
    agent: str, events: Iterable[Mapping[str, Any]], model: str | None = None
) -> AgentTrace:
    """A recording from before the grouping of the tools is held to the tools of its time."""
    events = list(events)
    listed = {tool for event in events for tool in (event.get("data") or {}).get("tools", [])}
    old = any(TOOL_PREFIX + tool in listed for tool in OLD_BASE_TOOLS)
    builder = TraceBuilder(agent, model, server_tools=OLD_BASE_TOOLS if old else None)
    for event in events:
        builder.feed(event)
    return builder.trace
