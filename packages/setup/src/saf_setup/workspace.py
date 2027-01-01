"""The folder that is opened with Claude: in a terminal, in VS Code or in a JetBrains IDE.

It holds the connection to the MCP server and leaves Claude only the support tools: nothing that
runs commands, changes files, uses the internet or sends a message. Nothing is written into the
person's own Claude settings.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from saf_core.programs import find_program

from . import guard
from .home import (
    HOME_VARIABLE,
    Home,
    base_folder,
    command,
    write_json,
    write_text,
)

SERVER = "support-agent"
#: The first one that refuses the tool if the rule before it fails ("onFailure": "block").
OLDEST_CLAUDE = (2, 1, 295)
TOO_OLD = "Claude Code is too old to keep to the support tools, or does not tell its version."
UPDATE = (
    f"It must be {'.'.join(map(str, OLDEST_CLAUDE))} or later. Look with: claude --version\n"
    "To update it, run: claude update"
)
#: Whole tools: Claude does not even see them (Claude Code documentation, "permissions").
NO_TOOLS = (
    *("Bash", "PowerShell", "Edit", "Write", "NotebookEdit"),
    *("Read", "Glob", "Grep", "WebFetch", "WebSearch", "Agent"),
)
#: These only read. Claude Code asks the person before every other tool, such as a note.
NO_QUESTION = ("read_ticket", "search_knowledge", "find_tickets")
GUIDE = """\
# Support agent

Open this folder in Claude Code: in a terminal, in VS Code or in a JetBrains IDE. Trust the folder
when Claude asks. Then type, for example: Triage ticket {ticket}

Claude can use only the support tools here. It writes internal notes, never to a customer.
If something does not work, run: {doctor}
"""


def server_entry(home: Home, mode: str = "serve") -> dict[str, Any]:
    """The server takes the key from the password store itself: Claude never gets it."""
    return {
        "command": sys.executable,
        "args": ["-m", "saf_setup.cli", mode, "--helpdesk", home.name],
        "env": {HOME_VARIABLE: base_folder().as_posix()},
    }


def expected_files(home: Home) -> dict[Path, Any]:
    """Every file that decides what Claude can do here."""
    allowed = [f"mcp__{SERVER}__{tool}" for tool in NO_QUESTION]
    return {
        home.workspace / ".mcp.json": {"mcpServers": {SERVER: server_entry(home)}},
        home.workspace / ".claude" / "settings.json": {
            "enabledMcpjsonServers": [SERVER],
            "disableAllHooks": False,  # wins over the personal settings
            "hooks": only_tools_of(SERVER),
            "permissions": {"deny": list(NO_TOOLS), "allow": allowed},
        },
    }


def only_tools_of(server: str) -> dict[str, Any]:
    """The rule that Claude Code asks before each tool (``guard.py``), in every program that opens
    the folder. Without a shell; if it cannot run, the tool is refused."""
    run = {
        "type": "command",
        "command": sys.executable,
        "args": ["-I", str(Path(guard.__file__).resolve()), f"mcp__{server}__"],
        "onFailure": "block",
    }
    return {"PreToolUse": [{"matcher": "*", "hooks": [run]}]}


def write_workspace(home: Home, ticket: str) -> None:
    for file, content in expected_files(home).items():
        write_json(file, content)
    write_text(
        home.workspace / "README.md",
        GUIDE.format(ticket=ticket or "<number>", doctor=command("doctor --fix")),
    )
    for file, text in _expected_skills(home).items():
        write_text(file, text)


def _expected_skills(home: Home) -> dict[Path, str]:
    folder = home.workspace / ".claude" / "skills"
    return {
        folder / skill.name / "SKILL.md": skill.joinpath("SKILL.md").read_text("utf-8")
        for skill in _skills()
    }


def _skills() -> list[Traversable]:
    packed = resources.files(__package__).joinpath("skills")
    if not packed.is_dir():  # a checkout, where the skills lie at the top
        packed = Path(__file__).resolve().parents[4] / "skills"
    return [item for item in packed.iterdir() if item.joinpath("SKILL.md").is_file()]


def changed_files(home: Home) -> list[str]:
    """Names of the files that are missing or say something else."""
    changed = []
    for file, content in expected_files(home).items():
        try:
            same = json.loads(file.read_text(encoding="utf-8")) == content
        except (OSError, ValueError):
            same = False
        if not same:
            changed.append(file.name)
    for file, text in _expected_skills(home).items():
        try:
            same = file.read_text(encoding="utf-8") == text
        except (OSError, ValueError):
            same = False
        if not same:
            changed.append(f"skill {file.parent.name}")
    return changed


def claude_program() -> str | None:
    return find_program("claude", (".exe", ".cmd"))


def is_new_enough(program: str) -> bool:
    """An older Claude Code goes on with a tool if ``guard.py`` cannot run. No answer: too old."""
    try:
        done = subprocess.run(  # noqa: S603 - found by its full path
            [program, "--version"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return False
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", done.stdout.strip())
    return found is not None and tuple(map(int, found.groups())) >= OLDEST_CLAUDE


def claude_command(home: Home, program: str) -> list[str]:
    """In a terminal, Claude can also leave out all other servers of this person. The settings are
    named, so that they count before the folder is trusted."""
    connection, settings = expected_files(home)
    return [
        *(program, "--strict-mcp-config", "--mcp-config", str(connection)),
        *("--tools", ",".join(guard.HARMLESS)),
        *("--settings", str(settings)),
    ]
