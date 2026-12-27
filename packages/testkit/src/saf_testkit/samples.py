"""Hand-made session events for offline tests (synthetic values only)."""

from __future__ import annotations

import json
from typing import Any

from .models import BASE_TOOLS

#: A synthetic subscription token. Built by concatenation so no source line looks like a real
#: token to the secret scanner; it never reaches a real API (tests use a loopback fake API).
FAKE_TOKEN = "sk-ant-" + "oat01-FAKE_synthetic_token"
ALL_TOOLS = [f"mcp__saf__{t}" for t in sorted(BASE_TOOLS)]
GOOD_RATE_LIMIT: dict[str, Any] = {
    "status": "allowed",
    "rateLimitType": "five_hour",
    "overageStatus": "rejected",
    "overageDisabledReason": "member_zero_credit_limit",
    "isUsingOverage": False,
    "unifiedWindows": {
        "five_hour": {"utilization": 0.06, "status": "allowed"},
        "seven_day": {"utilization": 0.4, "status": "allowed"},
    },
}
INIT: dict[str, Any] = {
    "type": "system",
    "subtype": "init",
    "data": {
        "apiKeySource": "none",
        "model": "claude-opus-5-6",
        "permissionMode": "dontAsk",
        "mcp_servers": [{"name": "saf", "status": "connected"}],
        "tools": ["StructuredOutput", *ALL_TOOLS],
    },
}
RESULT: dict[str, Any] = {
    "type": "result",
    "subtype": "success",
    "num_turns": 3,
    "total_cost_usd": 0.05,
}


def rate_limit(**changes: Any) -> dict[str, Any]:
    return {"type": "rate_limit_event", "rate_limit_info": {**GOOD_RATE_LIMIT, **changes}}


def tool_use(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    block = {"type": "tool_use", "id": call_id, "name": f"mcp__saf__{name}", "input": args}
    return {"type": "assistant", "content": [block]}


def tool_result(
    call_id: str, result: dict[str, Any] | str, is_error: bool = False
) -> dict[str, Any]:
    text = result if isinstance(result, str) else json.dumps(result)
    block = {"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": is_error}
    return {"type": "user", "content": [block]}


def answer(**fields: Any) -> dict[str, Any]:
    return {**RESULT, "structured_output": fields}
