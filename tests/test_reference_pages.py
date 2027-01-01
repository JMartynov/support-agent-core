"""docs/cli.md and docs/configuration.md name exactly what the programs accept."""

import argparse
import re
from collections.abc import Iterator
from importlib import import_module
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

DOCS = Path(__file__).resolve().parents[1] / "docs"
#: Heading in cli.md: module of the program.
PROGRAMS = {
    "saf-mcp-server": "saf_mcp_server.server",
    "support-agent": "saf_setup.cli",
    "ticket-sim": "saf_ticket_sim.cli",
    **{f"saf-cli {name}": "saf_core.reliability.cli" for name in ("audit", "health", "dlq")},
    **{f"saf-cli {name}": "saf_core.memory.cli" for name in ("memory", "gdpr")},
    "saf-cli note": "saf_core.reliability.note_cli",
    "saf-cli case": "saf_core.human_cases.cli",
    "saf-cli reply": "saf_core.replies.cli",
    "saf-cli change": "saf_core.changes.cli",
    "saf-cli picture": "saf_core.picture_release.cli",
    "saf-cli kb": "saf_core.knowledge.review_queue_cli",
    "saf-cli spend": "saf_core.llm_router.spend_cli",
    "saf-cli evals": "saf_evals.cli",
}
#: Heading in configuration.md: module and classes.
SETTINGS = {
    "mcp": "saf_mcp_server.auth:McpSection",
    "mcp.attachments": "saf_mcp_server.auth:AttachmentsSection",
    "mcp.support_chat": "saf_mcp_server.auth:SupportChatSection",
    "mcp.company_rules": "saf_mcp_server.company_rules:CompanyRule",
    "mcp.ticket_search": "saf_mcp_server.auth:TicketSearchSection",
    "mcp.sources": "saf_mcp_server.auth:SourceSection",
    "core": "saf_core.config:CoreSettings",
    "core.memory": "saf_core.config:MemorySettings",
    "Policy file": "saf_core.config:PolicyFile ClusterRules",
    "customer_replies": "saf_core.replies.config:RepliesConfig ScriptedApproverSection",
    "ticket_changes": "saf_core.changes.config:ChangesConfig",
    "picture_release": "saf_core.picture_release.config:PictureReleaseConfig",
    "human_cases": "saf_core.human_cases.config:HumanCasesConfig",
    "article_drafts": "saf_core.knowledge.article_drafts:ArticleDraftsConfig",
    "llm": "saf_core.llm_router.router:RouterConfig",
    "llm.tiers": "saf_core.llm_router.router:UpstreamConfig",
    "llm.daily_limit": "saf_core.llm_router.daily_limit:DailyLimitConfig",
}


class Found(BaseException):
    """Carries the parser out of the program before it does anything."""


def parser_of(module: str) -> argparse.ArgumentParser:
    def stop(self: argparse.ArgumentParser, *_: Any, **__: Any) -> None:
        raise Found(self)

    with patch.object(argparse.ArgumentParser, "parse_args", stop), pytest.raises(Found) as found:
        import_module(module).main(["program", "list"])
    parser: argparse.ArgumentParser = found.value.args[0]
    return parser


def commands(parser: argparse.ArgumentParser, path: str = "") -> Iterator[tuple[str, set[str]]]:
    """Each command without commands below it, and its options."""
    below = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    for action in below:
        for name, child in action.choices.items():
            yield from commands(child, f"{path} {name}".strip())
    if not below:
        shown = [a for a in parser._actions if a.help != argparse.SUPPRESS]
        names = {option for action in shown for option in action.option_strings}
        yield path, {name for name in names if name.startswith("--")} - {"--help"}


def section(page: str, title: str) -> str:
    text = (DOCS / page).read_text(encoding="utf-8")
    found = re.search(rf"^#+ {re.escape(title)}\n(.*?)(?=^##+ |\Z)", text, re.M | re.S)
    assert found, f"{page} has no section {title!r}"
    return found[1]


def named(text: str) -> set[str]:
    return set(re.findall(r"(?<![\w-])--[a-z][a-z-]+", text))


@pytest.mark.parametrize("title", PROGRAMS)
def test_each_command_and_option_is_described(title: str) -> None:
    group = title.partition(" ")[2]
    found = dict(commands(parser_of(PROGRAMS[title])))
    found = {path: o for path, o in found.items() if path.split(" ")[0] == group} or found
    text = section("cli.md", title)
    if "#approvers" in text:
        text += section("cli.md", "Approvers")
    for command in filter(None, (path.split(" ")[-1] for path in found)):
        assert re.search(rf"\b{command}`", text), f"{title} {command}"
    # "claude --agent" is an option of another program, named in the section of evals.
    foreign = {"--agent"} if title == "saf-cli evals" else set()
    assert named(text) - foreign == set().union(*found.values())
    # The row of a command has only options of this command; the others stand in the text around.
    lines = text.splitlines()
    around = named("\n".join(line for line in lines if not re.match(r"\| `[a-z]|\$", line)))
    for path, options in found.items():
        row = f"| `{path}` |"
        rows = [x for x in lines if x.startswith((row, row.replace(group, "reply", 1)))]
        for written in map(named, rows):
            assert written <= options <= written | around, path


@pytest.mark.parametrize("title", SETTINGS)
def test_each_setting_is_described(title: str) -> None:
    module, _, classes = SETTINGS[title].partition(":")
    models = [getattr(import_module(module), name) for name in classes.split()]
    names = {name for model in models for name in model.model_fields}
    if title == "core":  # the object holds what was read from the named files
        names = names - {"policy", "kill_switch", "rubric"} | {"policy_files", "rubric_file"}
    written = re.findall(r"^\| `(\w+)` \|", section("configuration.md", title), re.M)
    assert set(written) == names
