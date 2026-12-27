"""Core #117: every command and setting in the guide for engineers exists."""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path

import yaml
from saf_core.replies import cli
from saf_core.replies.config import RepliesConfig
from saf_core.replies.models import ReplyState
from saf_mcp_server.auth import McpSection
from saf_mcp_server.server import parse_args

PAGE = Path(__file__).resolve().parents[1] / "docs" / "question-to-reply.md"
TEXT = PAGE.read_text(encoding="utf-8")


def blocks(language: str) -> list[str]:
    found = re.findall(rf"^ *```{language}\n(.*?)^ *```$", TEXT, flags=re.MULTILINE | re.DOTALL)
    assert found, language
    return found


def test_every_command_is_accepted() -> None:
    lines = [line.strip() for block in blocks("bash") for line in block.splitlines()]
    for line in lines:
        if line.startswith("claude mcp add"):  # PowerShell 5.1 swallows a bare --
            assert " '--' " in line and " -- " not in line, line
    lines.remove("read -rs SENDING_KEY_NAME && export SENDING_KEY_NAME")
    seen = set()
    for line in lines:
        args = shlex.split(re.sub(r"<([^>]*)>", lambda m: m[1].replace(" ", "_"), line))
        if "saf-mcp-server" in args:
            parse_args(args[args.index("saf-mcp-server") + 1 :])
            continue
        assert args[:5] == ["uv", "run", "--directory", "connector", "saf-cli"], line
        assert args[5] == "reply", line
        seen.add(cli._parser().parse_args(args[6:]).command)
    assert seen == {"register", "list", "approve", "reject", "check", "resolve"}


def test_the_settings_are_read() -> None:
    (settings,) = (yaml.safe_load(block) for block in blocks("yaml"))
    assert McpSection.model_validate({"tenant_id": "t", **settings["mcp"]}).ticket_search.enabled
    replies = RepliesConfig.model_validate(settings["customer_replies"])
    assert replies.enabled and replies.test_targets_only
    desktop, rules = (json.loads(block) for block in blocks("json"))
    args = desktop["mcpServers"]["support-agent"]["args"]
    parse_args(args[args.index("saf-mcp-server") + 1 :])
    assert len(rules["permissions"]["deny"]) == 2


def test_every_state_is_explained() -> None:
    table = TEXT.split("## What Claude can tell you afterwards")[1].split("\n## ")[0]
    assert set(re.findall(r"`([A-Z_]{4,})`", table)) == {state.value for state in ReplyState}
