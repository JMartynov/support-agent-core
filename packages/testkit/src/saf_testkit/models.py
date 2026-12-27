"""Data shapes of a Claude session: the trace, the billing state and the run statuses.

A trace is the harness's own, SDK-independent record of one Claude session, so recorded traces
can be graded offline without the SDK or a model.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import steps

SERVER = "saf"
TOOL_PREFIX = f"mcp__{SERVER}__"
#: What every server offers. The support chat adds parts and a kind to them, no tool.
BASE_TOOLS = frozenset({steps.READ, steps.KNOWLEDGE, steps.NOTE})
#: Exactly the tools a session may list at init: the MCP tools and the structured answer.
SESSION_TOOLS = frozenset({"StructuredOutput", *(TOOL_PREFIX + t for t in BASE_TOOLS)})
PERMISSION_MODE = "dontAsk"
#: The model name the CLI gives its own messages (errors, limits): not a model response.
SYNTHETIC_MODEL = "<synthetic>"
OUTCOMES = (
    "note_recorded",
    "handed_to_human",
    "answered",
    "refused",
    "blocked",
    "unknown_outcome",
    "error",
)
#: Run statuses. LIMIT_REACHED, PAID_USAGE_BLOCKED and BILLING_NOT_VERIFIED stop a suite on
#: purpose; they are not test failures.
RunStatus = Literal[
    "PASS",
    "FAIL",
    "REVIEW",
    "ERROR",
    "LIMIT_REACHED",
    "PAID_USAGE_BLOCKED",
    "BILLING_NOT_VERIFIED",
    "SKIPPED",
]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolCall(Record):
    id: str
    name: str  # without the mcp__saf__ prefix for the server's tools
    input: dict[str, Any] = Field(default_factory=dict)
    is_error: bool = False
    #: The tool result's JSON object, if its text was one.
    result: dict[str, Any] | None = None
    #: The result text (capped), for errors and the report.
    text: str = ""


class InitInfo(Record):
    model: str | None = None
    api_key_source: str | None = None
    permission_mode: str | None = None
    mcp_servers: list[dict[str, str]] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)


class Billing(Record):
    """What the CLI's rate_limit_event said about the subscription (no account ids)."""

    events: int = 0
    status: str | None = None
    overage_status: str | None = None
    overage_disabled_reason: str | None = None
    using_overage: bool = False
    #: Some event did not say isUsingOverage=false exactly (missing, null, "true", 1, ...).
    overage_unconfirmed: bool = False
    #: Some event carried overageInUse other than exactly false (a flag separate from the above).
    overage_in_use: bool = False
    #: Overage/credit fields the harness does not know by name, latest value per field.
    overage_fields: dict[str, Any] = Field(default_factory=dict)
    #: Names of those fields that signalled use at any point (fail closed).
    overage_signals: list[str] = Field(default_factory=list)
    #: Utilisation 0..1 per window (five_hour, seven_day, ...): latest per window in a session,
    #: highest across the sessions of a run.
    utilization: dict[str, float] = Field(default_factory=dict)
    resets_at: int | None = None


class AgentTrace(Record):
    agent: str
    init: InitInfo | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    final_text: str = ""
    structured_output: dict[str, Any] | None = None
    num_turns: int = 0
    #: Model responses seen (one response may arrive as several assistant events).
    responses: int = 0
    #: The result's total_cost_usd: a client-side estimate, not a charge on a subscription.
    #: ``None`` when no result arrived (the runner then charges the run budget).
    cost_estimate_usd: float | None = None
    result_subtype: str | None = None
    is_error: bool = False
    errors: list[str] = Field(default_factory=list)
    #: A driver failure: timeout, CLI crash, stopped with a sibling session, harness error.
    failure: str | None = None
    #: Set when the run stopped on purpose: limit reached, paid usage possible, auth source.
    stop: str | None = None
    stop_detail: str = ""
    billing: Billing = Field(default_factory=Billing)

    def calls(self, tool: str) -> list[ToolCall]:
        return [c for c in self.steps if tool in (c.name, c.name.partition(":")[0])]

    @property
    def steps(self) -> list[ToolCall]:
        return taken_apart(self.tool_calls)


def taken_apart(calls: Iterable[ToolCall]) -> list[ToolCall]:
    """The tool calls as steps (``steps.py``): one entry per part, with its own answer."""
    return [
        call.model_copy(
            update={
                "name": name,
                "input": given,
                "result": answer,
                "is_error": call.is_error or "error" in (answer or {}),
            }
        )
        for call in calls
        for name, given, answer in steps.taken_apart(call.name, call.input, call.result)
    ]
