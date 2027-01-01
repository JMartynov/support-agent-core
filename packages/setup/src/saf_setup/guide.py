"""The setup with Claude as a guide.

Claude explains the steps, looks at the state and starts repairs. It gets three tools for that and
no other. A key, an address or the subject of a ticket never passes through it: the person types
and chooses in a window of this program (``support-agent connect``).
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from saf_adapter_sdk.setup import Finding

from . import guard, settings, workspace
from .dialog import NoAnswer, Terminal
from .home import Home, command, write_json
from .log import LOGGER

SERVER = "support-agent-setup"
STATUS, REPAIR, WINDOW = "setup_status", "repair_setup", "open_connect_window"
FIRST_WORDS = "Guide me through the setup of the support agent."
INSTRUCTIONS = f"""\
You guide a person through connecting their helpdesk with Claude Code. Speak their language, in
short steps, one step at a time, without technical words where possible.

1. Call {STATUS}. It says what is done, what is wrong and what to do.
2. If nothing is connected, explain "how_to_get_access". An administrator of the helpdesk may have
   to do it. Offer to help with each error message that they describe.
3. The access is typed only into a window of the setup program: call {WINDOW}. If it cannot open
   one, the person runs "connect_command" in a second terminal. There they also choose the test
   tickets.
4. When the person says that they are done, call {STATUS} again. For a finding with the level
   "problem" explain the advice. If "repair_can_help" is true, offer {REPAIR}.
5. When "ready" is true, say so and that they can leave with /exit. The program then shows how to
   start.

Never ask for a key, a password or a connection code. If one is pasted here, say that it is no
longer secret and must be replaced with a new one. Do not claim that something works before
{STATUS} says so.
"""


class Listener(Terminal):
    """Keeps what the program would show. The standard input and output belong to Claude here, so
    every question ends the work: only the person may answer it."""

    def __init__(self) -> None:
        self.findings: list[Finding] = []

    def say(self, text: str) -> None:
        return None

    def show(self, finding: Finding) -> None:
        self.findings.append(finding)

    def secret(self, question: str) -> str:
        raise NoAnswer("only the person may type this")

    @staticmethod
    def _line(prompt: str) -> str:
        raise NoAnswer("only the person may answer this")


#: Runs the doctor with this listener; True repairs. The answer is the number of problems.
Examine = Callable[[Listener, bool], int]


class Guide:
    def __init__(self, home: Home, how_to_get_access: str, examine: Examine) -> None:
        self._home = home
        self._access = how_to_get_access
        self._examine = examine

    def status(self) -> dict[str, Any]:
        """What is done, what is wrong, and what the person has to do next."""
        return self._report(repair=False)

    def repair(self) -> dict[str, Any]:
        """Repair what is safe: missing or changed files of this program, another path of the same
        server. Changes nothing in the helpdesk."""
        LOGGER.info("guide: repair")
        return self._report(repair=True)

    def window(self) -> dict[str, Any]:
        """Open a window in which the person types the access and chooses the test tickets."""
        words = [sys.executable, "-m", "saf_setup.cli", "connect", "--helpdesk", self._home.name]
        if sys.platform != "win32":  # no way that works on every desktop
            return {"opened": False, "connect_command": command("connect")}
        subprocess.Popen(  # noqa: S603 - this program itself
            [*words, "--wait"], creationflags=subprocess.CREATE_NEW_CONSOLE, close_fds=True
        )
        LOGGER.info("guide: window opened")
        return {"opened": True}

    def _report(self, *, repair: bool) -> dict[str, Any]:
        report: dict[str, Any] = {"connect_command": command("connect")}
        if not self._home.is_set_up:
            return report | {
                "connected": False,
                "ready": False,
                "how_to_get_access": self._access,
            }
        listener = Listener()
        try:
            problems = self._examine(listener, repair)
        except NoAnswer:  # a repair needs the person
            problems = 1
            report["next"] = "The person has to type something: open the connect window."
        report["findings"] = [
            {
                "level": f.level,
                "code": f.code,
                "text": f.text.split(" It says: ")[0],
                "advice": f.advice,
            }
            for f in listener.findings
        ]
        tickets = _test_tickets(self._home)
        return report | {
            "connected": True,
            "test_tickets": tickets,
            "repair_can_help": bool(problems) and not repair,
            "ready": not problems and bool(tickets),
        }


def _test_tickets(home: Home) -> list[str]:
    try:
        return list(settings.read_config(home)["mcp"].get("test_ticket_allowlist") or [])
    except (OSError, ValueError, KeyError, yaml.YAMLError):
        return []


def build_server(guide: Guide) -> MCPServer:
    server = MCPServer(SERVER, instructions=INSTRUCTIONS)
    looks = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    acts = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
    server.add_tool(guide.status, name=STATUS, annotations=looks)
    server.add_tool(guide.repair, name=REPAIR, annotations=acts)
    server.add_tool(guide.window, name=WINDOW, annotations=acts)
    return server


def folder(home: Home) -> Path:
    return home.folder / "guide"


def claude_command(home: Home, program: str) -> list[str]:
    """Writes the two files for this one conversation and names them."""
    connection, rules = folder(home) / "mcp.json", folder(home) / "settings.json"
    entry = workspace.server_entry(home, "guide")
    # Claude tells the person what to type, so the server must know how this program is called.
    own = {name: value for name, value in os.environ.items() if name.startswith("SUPPORT_AGENT_")}
    entry["env"] = own | entry["env"]
    write_json(connection, {"mcpServers": {SERVER: entry}})
    write_json(
        rules,
        {
            "disableAllHooks": False,
            "hooks": workspace.only_tools_of(SERVER),
            "permissions": {
                "deny": list(workspace.NO_TOOLS),
                "allow": [f"mcp__{SERVER}__{STATUS}"],
            },
        },
    )
    return [
        *(program, "--strict-mcp-config", "--mcp-config", str(connection)),
        *("--tools", ",".join(guard.HARMLESS)),
        *("--settings", str(rules), FIRST_WORDS),
    ]
