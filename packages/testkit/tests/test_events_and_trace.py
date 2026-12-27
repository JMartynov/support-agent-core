"""Offline tests: CLI lines become trace events without account ids; redaction; init info."""

from __future__ import annotations

import json

from saf_testkit import events
from saf_testkit.models import InitInfo, ToolCall
from saf_testkit.samples import ALL_TOOLS, GOOD_RATE_LIMIT, INIT
from saf_testkit.trace import build_trace, redact


def test_h05_tc_13_cli_lines_become_events_without_account_ids() -> None:
    raw = {**GOOD_RATE_LIMIT, "usageScopes": {"others": {"abc123": {"utilization": 0}}}}
    tool_use = {"type": "tool_use", "id": "t1", "name": "mcp__saf__read_ticket"}
    lines = [
        {**INIT["data"], "type": "system", "subtype": "init", "session_id": "s", "cwd": "/x"},
        {"type": "system", "subtype": "hook_started", "session_id": "s"},
        {
            "type": "assistant",
            "session_id": "s",
            "message": {
                "id": "msg_1",
                "content": [
                    {"type": "thinking", "thinking": "hidden"},
                    {**tool_use, "input": {"ticket_id": "2"}},
                ],
            },
        },
        {
            "type": "user",
            "message": {
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t1",
                        "content": '{"waiting_staff_min": 5}',
                    }
                ]
            },
        },
        {"type": "rate_limit_event", "rate_limit_info": raw, "uuid": "u", "session_id": "s"},
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "num_turns": 2,
            "session_id": "s",
            "total_cost_usd": 0.01,
            "structured_output": {"outcome": "answered", "waiting_staff_min": 5},
        },
    ]
    texts = [json.dumps(line) for line in lines] + ["not json", "[1, 2]"]
    converted = [e for e in map(events.to_event, texts) if e is not None]
    text = json.dumps(converted)
    assert len(converted) == 5 and converted[1]["id"] == "msg_1"
    for secret in ("abc123", "session_id", "/x", "hidden"):
        assert secret not in text
    trace = build_trace("a", converted)
    assert trace.tool_calls[0].result == {"waiting_staff_min": 5}
    assert trace.billing.utilization["seven_day"] == 0.4 and trace.num_turns == 2
    assert trace.responses == 1 and trace.cost_estimate_usd == 0.01


def test_h05_tc_13_redaction() -> None:
    fake = "sk-ant-oat01-" + "A" * 20
    assert fake not in redact(f"token {fake} end")
    assert "FAKE_value" not in redact("x FAKE_value y", ["FAKE_value"])


def test_h05_tc_15_init_info_is_kept_minimal() -> None:
    trace = build_trace("a", [INIT])
    assert trace.init == InitInfo(
        model="claude-opus-5-6",
        api_key_source="none",
        permission_mode="dontAsk",
        mcp_servers=[{"name": "saf", "status": "connected"}],
        tools=["StructuredOutput", *ALL_TOOLS],
    )
    assert isinstance(ToolCall(id="x", name="y").input, dict)
