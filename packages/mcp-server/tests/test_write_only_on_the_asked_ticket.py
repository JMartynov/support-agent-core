"""A real run wrote a note on the probable duplicate, which nobody had asked about. The rule stands
where every host reads it: server instructions, each writing tool, the chat guide, the skills."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp_testkit import CLEAN, list_tools, run_sync
from saf_mcp_server import chat
from saf_mcp_server.server import ASKED_ONLY, INSTRUCTIONS, WRITE_TOOLS
from test_h07_reply_tools import ReplyHarness

SKILLS = Path(__file__).resolve().parents[3] / "skills"


def test_the_instructions_and_every_writing_tool_carry_the_rule(tmp_path: Path) -> None:
    assert ASKED_ONLY in INSTRUCTIONS
    tools = {t.name: t for t in run_sync(list_tools(ReplyHarness(tmp_path, [CLEAN]).server))}
    for name, tool in tools.items():
        writes = name in WRITE_TOOLS or name == "prepare_customer_reply"
        about = tool.input_schema["properties"].get("ticket_id", {}).get("description", "")
        assert ("that the engineer asked about, no other one" in about) == writes, name


def test_the_chat_guide_carries_the_rule() -> None:
    text = chat.guide([])
    assert "the tickets they ask about; write on no others" in text
    assert "Name a probable duplicate and propose the next step" in text


@pytest.mark.parametrize("skill", ["triage", "reply-draft", "l1-l2-handoff", "sla-audit"])
def test_the_skills_that_write_carry_the_rule(skill: str) -> None:
    text = " ".join((SKILLS / f"ticket-{skill}" / "SKILL.md").read_text(encoding="utf-8").split())
    assert "Write only on a ticket that the engineer asked about" in text
    assert "write nothing on the duplicate" in text
