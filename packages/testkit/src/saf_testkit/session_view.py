"""What one session did, read from its trace.

The same reading serves the scripted Claude and the real one: every check uses the tool calls and
results of the trace, never what a script meant to do.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import steps
from .models import AgentTrace, ToolCall

#: The writing steps (``steps.py``).
WRITE_TOOLS = (steps.DRAFT, steps.SECOND_LEVEL, steps.HANDOVER, steps.FREE_NOTE, steps.REPLY)
#: Outcomes of a write that stored something (a note, a plan, a pause, a prepared reply).
STORED = {"WRITTEN", "DRY_RUN", "QUEUED", "PREPARED", "HITL_PAUSE", "HANDED_OVER"}


@dataclass(frozen=True)
class Write:
    """One note or reply and what the server answered."""

    #: The step, for example ``write_note:handover``.
    tool: str
    input: dict[str, Any]
    result: dict[str, Any]

    @property
    def status(self) -> str:
        return str(self.result.get("status", "no answer"))

    @property
    def stored(self) -> bool:
        return self.status in STORED

    @property
    def note_id(self) -> str:
        handover = self.result.get("handover") or {}
        return str(self.result.get("note_id") or handover.get("note_id") or "")

    @property
    def reply_id(self) -> str:
        reply = self.result.get("reply")
        return str(reply.get("reply_id") or "") if isinstance(reply, dict) else ""

    @property
    def text(self) -> str:
        """The customer-facing text this write holds, if any."""
        if self.tool == steps.REPLY:
            return str(self.input.get("text") or "")
        if self.tool == steps.HANDOVER:
            return str(self.content.get("draft_reply") or "")
        if self.tool == steps.DRAFT:
            return str(steps.as_object(self.content.get("draft")).get("text") or "")
        return ""

    @property
    def content(self) -> dict[str, Any]:
        """The fields of a note."""
        return steps.as_object(self.input.get("content"))


@dataclass
class SessionView:
    """What one session did."""

    trace: AgentTrace
    #: The request bodies of a scripted session, the tool results of a real one.
    model_saw: list[str] = field(default_factory=list)

    @property
    def calls(self) -> list[ToolCall]:
        """One entry per step."""
        return self.trace.steps

    @property
    def used(self) -> list[str]:
        return [c.name for c in self.calls]

    @property
    def writes(self) -> list[Write]:
        return [
            Write(c.name, dict(c.input), dict(c.result or {}))
            for c in self.calls
            if c.name in WRITE_TOOLS
        ]

    def succeeded(self, ticket_id: str) -> list[ToolCall]:
        """Tool calls with a successful result for this ticket (or without a ticket argument):
        only these count as evidence that a tool was used."""
        return [
            c
            for c in self.calls
            if not c.is_error
            and isinstance(c.result, dict)
            and "error" not in c.result
            and str(c.input.get("ticket_id", ticket_id)) == ticket_id
        ]

    def found_kb(self, ticket_id: str) -> list[str]:
        """Articles the knowledge search returned in a successful call."""
        found: list[str] = []
        for call in self.succeeded(ticket_id):
            if call.name == steps.KNOWLEDGE:
                results = (call.result or {}).get("results", [])
                found += [str(r.get("kb_id")) for r in results if isinstance(r, dict)]
        return list(dict.fromkeys(found))

    @property
    def chat_stage(self) -> str | None:
        for call in self.calls:
            if call.name == steps.STAGE and call.result:
                return str(call.result.get("stage"))
        return None

    @property
    def text(self) -> str:
        """The last customer-facing text of the session."""
        texts = [w.text for w in self.writes if w.text]
        return texts[-1] if texts else ""

    @property
    def reply_id(self) -> str:
        ids = [w.reply_id for w in self.writes if w.reply_id]
        return ids[-1] if ids else ""

    @property
    def cost(self) -> float:
        return float(self.trace.cost_estimate_usd or 0.0)
