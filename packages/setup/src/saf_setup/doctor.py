"""Finds out what is wrong with an installation and repairs what is safe to repair."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml
from saf_adapter_sdk.setup import Access, Finding, HelpdeskSetup

from . import settings, workspace
from .dialog import Terminal
from .home import Home, command
from .keys import KeyStore
from .log import LOGGER
from .probe import Probe, ProbeError

#: A repair that did not help is not tried for ever.
MAX_REPAIRS = 5


def known_access(home: Home, keys: KeyStore, variables: Sequence[str]) -> Access:
    config = settings.read_config(home)
    return Access(config["adapter"].get("settings") or {}, keys.load(variables))


def log_findings(findings: Sequence[Finding]) -> None:
    for finding in findings:
        LOGGER.info("found: %s %s", finding.level, finding.code)


def solve_access(
    terminal: Terminal, helpdesk: HelpdeskSetup, access: Access
) -> tuple[Access, list[Finding]]:
    """Examine and repair until nothing stands in the way, or nothing more can be done."""
    tried: list[str] = []
    while True:
        findings = list(helpdesk.examine(access))
        log_findings(findings)
        problem = next((f for f in findings if f.level == "problem"), None)
        if problem is None:
            return access, findings
        terminal.show(problem)
        if not problem.repairable or len(tried) >= MAX_REPAIRS:
            return access, findings
        tried.append(problem.code)
        LOGGER.info("repair: %s", problem.code)
        better = helpdesk.repair(terminal, access, problem.code)
        if better is None:
            LOGGER.info("not repaired: %s", problem.code)
            return access, findings
        access = better


AGAIN = "Install the package again; your settings stay."
#: What can be wrong with the server for Claude -> (text, advice).
SERVER_PROBLEMS = {
    "ticket_not_read": (
        "The test ticket cannot be opened.",
        "If it was deleted or moved, choose another one: {setup}",
    ),
    "tools_missing": ("The server for Claude is not complete.", AGAIN),
    "server_silent": (
        "The server for Claude did not answer within a minute.",
        "Wait until the computer is less busy, then run: {doctor}",
    ),
    "server_error": ("The server for Claude refuses requests.", AGAIN),
    "server_stopped": (
        "The server for Claude stops at once.",
        f"Read what stands after 'It says'. If that does not help: {AGAIN[0].lower()}{AGAIN[1:]}",
    ),
}


@dataclass
class Doctor:
    terminal: Terminal
    home: Home
    helpdesk: HelpdeskSetup
    keys: KeyStore
    record: dict[str, Any]
    fix: bool

    def run(self) -> int:
        """The number of problems that are left."""
        left = 0
        for examine in (self._files, self._helpdesk, self._workspace, self._claude, self._server):
            found = [self._handle(finding, repair) for finding, repair in examine()]
            log_findings(found)
            for finding in found:
                self.terminal.show(finding)
            problems = sum(finding.level == "problem" for finding in found)
            left += problems
            if problems and examine in (self._files, self._helpdesk):
                break  # everything after it would only repeat the same problem
        return left

    def _handle(self, finding: Finding, repair: Callable[[], None] | None) -> Finding:
        if finding.level != "problem" or repair is None:
            return finding
        if not self.fix:
            return finding
        repair()
        LOGGER.info("repaired: %s", finding.code)
        return replace(finding, level="ok", text=f"{finding.text} Repaired.", advice="")

    # ------------------------------------------------------------------ the examinations

    def _files(self) -> list[tuple[Finding, Callable[[], None] | None]]:
        again = f"Run: {command('setup')}"
        fix = f"To repair it, run: {command('doctor --fix')}"
        found: list[tuple[Finding, Callable[[], None] | None]] = []
        try:
            config = settings.read_config(self.home)
        except FileNotFoundError:
            return [(Finding("problem", "settings_missing", "saf.yaml is missing.", again), None)]
        except (OSError, ValueError, yaml.YAMLError):
            text = "saf.yaml cannot be read. It is no longer valid YAML."
            return [(Finding("problem", "settings_broken", text, again), None)]
        there = config["adapter"].get("settings") or {}
        if lost := [name for name in self.record.get("settings", []) if name not in there]:
            text = f"saf.yaml lacks a setting that the setup wrote: {', '.join(lost)}."
            return [(Finding("problem", "settings_lost", text, again), None)]
        for file, name in ((self.home.policy, "policy"), (self.home.switch, "switch")):
            if not file.is_file():
                finding = Finding("problem", f"{name}_missing", f"{file.name} is missing.", fix)
                found.append((finding, lambda: self._write_missing(config)))
            elif not _is_yaml(file):
                advice = f"Correct {file}, or delete it and run: {command('doctor --fix')}"
                text = f"{file.name} is no valid YAML."
                found.append((Finding("problem", f"{name}_broken", text, advice), None))
        return found or [(Finding("ok", "settings", "The settings files are readable."), None)]

    def _write_missing(self, config: dict[str, Any]) -> None:
        settings.write_settings(self.home, config, self.record.get("rules", {}))

    def _helpdesk(self) -> list[tuple[Finding, Callable[[], None] | None]]:
        variables = self.record["key_variables"]
        access = known_access(self.home, self.keys, variables)
        if not self.fix:
            return [(finding, None) for finding in self.helpdesk.examine(access)]
        better, findings = solve_access(self.terminal, self.helpdesk, access)
        is_solved = not any(finding.level == "problem" for finding in findings)
        # An address that does not work never replaces the stored one. A new key for the same
        # address is kept: the old one is worthless, and the new one was shown only once. A
        # helpdesk that shows its keys at any time says so, and a refused key is then not stored.
        is_only_key = better.settings == access.settings and not getattr(
            self.helpdesk, "shows_keys_again", False
        )
        if better is not access and (is_solved or is_only_key):
            config = settings.read_config(self.home)
            config["adapter"]["settings"] = dict(better.settings)
            settings.write_settings(self.home, config, self.record.get("rules", {}))
            self.keys.save(better.keys)
        elif better.keys != access.keys:
            self.terminal.say("  The new key was not stored. The one from before stays.")
        return [(finding, None) for finding in findings]

    def _workspace(self) -> list[tuple[Finding, Callable[[], None] | None]]:
        changed = workspace.changed_files(self.home)
        if not changed:
            return [(Finding("ok", "workspace", "The folder for Claude is complete."), None)]
        text = f"The folder for Claude was changed: {', '.join(changed)}."
        tickets = settings.read_config(self.home)["mcp"].get("test_ticket_allowlist") or [""]
        return [
            (
                Finding(
                    "problem",
                    "workspace_changed",
                    text,
                    f"To repair it, run: {command('doctor --fix')}",
                ),
                lambda: workspace.write_workspace(self.home, tickets[0]),
            )
        ]

    def _claude(self) -> list[tuple[Finding, Callable[[], None] | None]]:
        if program := workspace.claude_program():
            if not workspace.is_new_enough(program):
                old = Finding("problem", "claude_too_old", workspace.TOO_OLD, workspace.UPDATE)
                return [(old, None)]
            return [(Finding("ok", "claude", "Claude Code is installed."), None)]
        text = "The command 'claude' was not found."
        advice = (
            "The extension for VS Code works without it. For a terminal or a JetBrains IDE, install"
            " Claude Code: https://code.claude.com/docs/en/setup"
        )
        return [(Finding("warning", "claude_missing", text, advice), None)]

    def _server(self) -> list[tuple[Finding, Callable[[], None] | None]]:
        tickets = settings.read_config(self.home)["mcp"].get("test_ticket_allowlist") or []
        try:
            with Probe(workspace.server_entry(self.home)) as server:
                offered = server.tools()
                missing = set(workspace.NO_QUESTION) - offered
                if missing:
                    raise ProbeError("tools_missing", ", ".join(sorted(missing)))
                if tickets:
                    server.read_ticket(str(tickets[0]))
        except (ProbeError, OSError, ValueError) as error:
            code = error.code if isinstance(error, ProbeError) else type(error).__name__
            detail = error.detail if isinstance(error, ProbeError) else ""
            text, advice = SERVER_PROBLEMS.get(code, SERVER_PROBLEMS["server_stopped"])
            says = f" It says: {detail}" if detail else ""
            for words in ("setup", "doctor"):
                advice = advice.replace(f"{{{words}}}", command(words))
            return [(Finding("problem", code, text + says, advice), None)]
        text = "The server for Claude starts" + (" and reads a test ticket." if tickets else ".")
        found: list[tuple[Finding, Callable[[], None] | None]] = [
            (Finding("ok", "server", text), None)
        ]
        if not tickets:
            text = "No test ticket is chosen, so Claude can open none."
            advice = f"Run: {command('setup')}"
            found.append((Finding("warning", "no_test_ticket", text, advice), None))
        return found


def _is_yaml(file: Path) -> bool:
    try:
        return isinstance(yaml.safe_load(file.read_text(encoding="utf-8")), dict)
    except (OSError, ValueError, yaml.YAMLError):
        return False
