"""Claude Code ``stream-json`` lines -> trace events (see trace.py).

Only what grading and the guards need is kept: no session ids, cwd, account-scoped usage ids or
other fields of the CLI's messages.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from .overage import watched_fields

Event = dict[str, Any]

INIT_FIELDS = ("apiKeySource", "model", "permissionMode", "mcp_servers", "tools")
#: rate_limit_info fields the billing guards read (CLI 2.1.355, camelCase).
RATE_LIMIT_FIELDS = (
    "status",
    "resetsAt",
    "rateLimitType",
    "utilization",
    "overageStatus",
    "overageDisabledReason",
    "isUsingOverage",
    "overageInUse",
    "overageResetsAt",
    "unifiedWindows",
)
RESULT_FIELDS = (
    "subtype",
    "is_error",
    "num_turns",
    "total_cost_usd",
    "result",
    "structured_output",
    "errors",
    "api_error_status",
)
BLOCK_FIELDS = {
    "text": ("text",),
    "tool_use": ("id", "name", "input"),
    "tool_result": ("tool_use_id", "content", "is_error"),
}


def _picked(source: Mapping[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    return {k: source.get(k) for k in keys}


def blocks(content: object) -> list[Event]:
    """Text, tool use and tool result blocks (thinking and others are not needed)."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}] if content else []
    found = content if isinstance(content, list) else []
    return [
        {"type": b["type"], **_picked(b, BLOCK_FIELDS[b["type"]])}
        for b in found
        if isinstance(b, Mapping) and b.get("type") in BLOCK_FIELDS
    ]


def _message(line: Mapping[str, Any]) -> Mapping[str, Any]:
    message = line.get("message")
    return message if isinstance(message, Mapping) else {}


def _system(line: Mapping[str, Any]) -> Event | None:
    if line.get("subtype") != "init":
        return None
    return {"type": "system", "subtype": "init", "data": _picked(line, INIT_FIELDS)}


def _assistant(line: Mapping[str, Any]) -> Event:
    message = _message(line)
    return {
        "type": "assistant",
        "id": message.get("id"),  # one model response may arrive as several lines
        "model": message.get("model"),  # the model that answered (checked against the request)
        "content": blocks(message.get("content")),
        "error": line.get("error"),
    }


def _user(line: Mapping[str, Any]) -> Event:
    return {"type": "user", "content": blocks(_message(line).get("content"))}


def _rate_limit(line: Mapping[str, Any]) -> Event:
    raw = line.get("rate_limit_info")
    info = raw if isinstance(raw, Mapping) else {}
    kept = {k: info[k] for k in RATE_LIMIT_FIELDS if k in info}  # no account-scoped ids
    kept.update(watched_fields(info))  # unknown overage/credit fields stay visible (fail closed)
    return {"type": "rate_limit_event", "rate_limit_info": kept}


def _result(line: Mapping[str, Any]) -> Event:
    return {"type": "result", **_picked(line, RESULT_FIELDS)}


CONVERTERS: dict[str, Callable[[Mapping[str, Any]], Event | None]] = {
    "system": _system,
    "assistant": _assistant,
    "user": _user,
    "rate_limit_event": _rate_limit,
    "result": _result,
}


def to_event(line: str) -> Event | None:
    """The trace event of one stdout line; ``None`` for lines not needed or not JSON."""
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not isinstance(data, Mapping):
        return None
    convert = CONVERTERS.get(str(data.get("type")))
    return convert(data) if convert is not None else None
