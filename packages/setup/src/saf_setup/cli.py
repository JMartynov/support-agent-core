"""support-agent: connects a helpdesk with Claude on this computer.

support-agent setup          set everything up, step by step; repeat it at any time
support-agent connect        only the connection and the test tickets
support-agent doctor --fix   find problems and repair what is safe to repair
support-agent start          open Claude in this terminal
support-agent log            show where the log is, and its last lines
support-agent undo           remove what the setup made on this computer
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from importlib.metadata import entry_points
from typing import Any, TypeVar

import yaml
from saf_adapter_sdk.setup import SETUPS_GROUP, Access, HelpdeskError, HelpdeskSetup

from . import guide, settings, workspace
from .dialog import NoAnswer, Terminal
from .doctor import Doctor, known_access, solve_access
from .home import HELPDESK_VARIABLE, Home, command, write_json
from .keys import SERVICE, KeyStore
from .log import LOGGER, close_log, log_error, open_log
from .steps import SetupError, Step

LOG_LINES = 30
T = TypeVar("T")


def installed() -> dict[str, Any]:
    return {entry.name: entry for entry in entry_points(group=SETUPS_GROUP)}


def chosen_name(wanted: str | None) -> str:
    names = sorted(installed())
    os.environ.pop(HELPDESK_VARIABLE, None)
    if wanted in names:
        if len(names) > 1:  # so that each command that is shown can be copied
            os.environ[HELPDESK_VARIABLE] = str(wanted)
        return str(wanted)
    if wanted is None and len(names) == 1:
        return names[0]
    there = ", ".join(names) or "none"
    raise SetupError("it is not clear which helpdesk", f"Add --helpdesk NAME. Installed: {there}")


class App:
    def __init__(self, name: str, terminal: Terminal) -> None:
        self.terminal = terminal
        self.home = Home.of(name)
        self.keys = KeyStore(name, self.home.folder / "settings" / "keys.json")
        self.helpdesk: HelpdeskSetup = installed()[name].load()()

    def record(self) -> dict[str, Any]:
        if not self.home.is_set_up:
            raise SetupError("nothing is set up yet", f"Run: {command('setup')}")
        return self.home.read_record()

    # ------------------------------------------------------------------ setup

    def setup(self, way: str | None = None) -> int:
        say = self.terminal.say
        say(f"\nSupport agent for {self.helpdesk.title}")
        say("Nothing is written to the helpdesk during the setup. Stop with Ctrl+C at any time.\n")
        way = way or self._way()
        LOGGER.info("way: %s", way)
        if way == "claude" and self._with_claude():
            return self._finish()
        self._connect()
        return self._finish()

    def connect(self) -> int:
        """What only the person does: the access and the choice of tickets."""
        self._connect()
        self.terminal.say("\nConnected.")
        return 0

    def _way(self) -> str:
        """Both ways lead to the same installation."""
        if workspace.claude_program() is None:
            self.terminal.say("Claude Code was not found, so this program asks the questions.\n")
            return "plain"
        self.terminal.say(
            "Claude can guide you: it explains the steps and helps with problems. It sees\n"
            "states and error codes, but no key, no address and no ticket text.\n"
            "It uses your Claude account. Without Claude, this program asks a few questions."
        )
        yes = self.terminal.confirm("Shall Claude guide you?")
        self.terminal.say("")
        return "claude" if yes else "plain"

    def _with_claude(self) -> bool:
        """True if everything is connected afterwards. Otherwise the program goes on alone."""
        program = workspace.claude_program()
        if program is None:
            self.terminal.say("Claude Code was not found. This program goes on without it.\n")
            return False
        if not workspace.is_new_enough(program):
            self.terminal.say(f"{workspace.TOO_OLD}\n{workspace.UPDATE}")
            self.terminal.say("This program goes on without it.\n")
            return False
        words = guide.claude_command(self.home, program)
        done = subprocess.run(words, cwd=guide.folder(self.home), check=False)  # noqa: S603
        LOGGER.info("guide ended: %d", done.returncode)
        if self.home.is_set_up:
            return True
        self.terminal.say("\nNothing is connected yet.")
        if not self.terminal.confirm("Go on without Claude?", default=True):
            raise SetupError("the setup is not finished", f"To go on, run: {command('setup')}")
        return False

    def _connect(self) -> None:
        say = self.terminal.say
        say("1 of 4  Connect the helpdesk")
        access = self._readable("account", self._access)
        say("\n2 of 4  Choose test tickets")
        tickets = self._readable("tickets", lambda: self._tickets(access))
        say("\n3 of 4  Rules")
        rules = self._readable("statuses", lambda: self._rules(access))
        self._write(access, tickets, rules)
        say(f"  The rules are examples. Go through them later: {self.home.policy}")

    def _finish(self) -> int:
        self.terminal.say("\n4 of 4  Try everything once")
        left = Doctor(
            self.terminal, self.home, self.helpdesk, self.keys, self.record(), fix=False
        ).run()
        if left:
            raise SetupError("the last check found a problem", f"Run: {command('doctor --fix')}")
        config = settings.read_config(self.home)
        self._how_to_start(config["mcp"]["test_ticket_allowlist"])
        return 0

    def _access(self) -> Access:
        return self._old_access() or self._new_access()

    def _old_access(self) -> Access | None:
        """A repeated setup does not ask for a key that still works."""
        if not self.home.is_set_up:
            return None
        try:
            access = known_access(self.home, self.keys, self.record()["key_variables"])
        except (OSError, ValueError, KeyError, yaml.YAMLError):
            return None
        findings = self.helpdesk.examine(access)
        if any(finding.level == "problem" for finding in findings):
            return None
        for finding in findings:
            self.terminal.show(finding)
        if not self.terminal.confirm("  Keep this connection?", default=True):
            return None
        return self.helpdesk.settled(access)  # also if somebody took the binding out of the file

    def _new_access(self) -> Access:
        while True:
            try:
                access = self.helpdesk.access(self.terminal)
            except ValueError as error:
                LOGGER.info("access refused before the first request")
                self.terminal.say(f"  {error}")
                continue
            access, findings = solve_access(self.terminal, self.helpdesk, access)
            for finding in findings:
                if finding.level != "problem":
                    self.terminal.show(finding)
            if not any(finding.level == "problem" for finding in findings):
                return self.helpdesk.settled(access)
            if not self.terminal.confirm("Try again with another address or key?", default=True):
                raise SetupError(
                    "the helpdesk is not connected; nothing was stored",
                    f"Solve the point marked with X, then run: {command('setup')}",
                )

    def _readable(self, what: str, work: Callable[[], T]) -> T:
        """The helpdesk can stop answering at any time, also after a good examination."""
        try:
            return work()
        except HelpdeskError as error:
            self.terminal.show(error.finding)
            raise SetupError(
                f"the {what} cannot be read; nothing was stored",
                f"Solve the point marked with X, then run: {command('setup')}",
            ) from None

    def _rules(self, access: Access) -> dict[str, Any]:
        """The person's own rules are never written again, so nothing is asked for them."""
        if self.home.policy.exists():
            self.terminal.say("  Your rules stay as they are.")
            if self._may_be_other_account(access):
                self.terminal.say(
                    "  !   Your rules may come from another account.\n"
                    f"      -> Check that the statuses in {self.home.policy} fit. To begin with\n"
                    "         new rules, delete this file and run the setup again."
                )
            return dict(self.home.read_record().get("rules") or {})
        return dict(self.helpdesk.rules(self.terminal, access))

    def _may_be_other_account(self, access: Access) -> bool:
        """Also true if nobody can tell any more which account it was before."""
        name = getattr(self.helpdesk, "account_setting", "")
        try:
            before = settings.read_config(self.home)["adapter"].get("settings") or {}
        except (OSError, ValueError, yaml.YAMLError):
            before = {}
        return bool(name) and before.get(name) != access.settings.get(name)

    def _tickets(self, access: Access) -> list[str]:
        """The agent opens only these, whatever anybody asks it."""
        choices = self.helpdesk.tickets(access)
        if not choices:
            self.terminal.say("  There is no ticket yet. Make a test ticket and run setup again.")
            return []
        self.terminal.say("  Claude can open only the tickets that you choose. Take test tickets.")
        tickets = self.terminal.choose("Tickets for the test", choices)
        LOGGER.info("test tickets chosen: %d", len(tickets))
        return tickets

    def _write(self, access: Access, tickets: Sequence[str], rules: dict[str, Any]) -> None:
        ticket = tickets[0] if tickets else ""
        config = settings.config_of(
            self.home, access.settings, self.helpdesk.acl_scopes, list(tickets)
        )
        record = {
            "key_variables": sorted(access.keys),
            "settings": sorted(access.settings),
            "rules": rules,
            "finished": True,
        }
        # First: from now on "undo" finds everything, also after a stop.
        write_json(self.home.record, record | {"finished": False})
        steps = (
            Step(
                "key",
                "The key is stored outside of the settings and of Claude.",
                ready=lambda: all(access.keys.values()),
                work=lambda: self.keys.save(access.keys),
                verify=self._key_is_stored(access),
            ),
            Step(
                "settings",
                "The settings are written.",
                ready=self._key_is_stored(access),
                work=lambda: settings.write_settings(self.home, config, rules),
                verify=lambda: settings.read_config(self.home) == config,
            ),
            Step(
                "workspace",
                "The folder for Claude is ready.",
                ready=self.home.config.is_file,
                work=lambda: workspace.write_workspace(self.home, ticket),
                verify=lambda: not workspace.changed_files(self.home),
            ),
            Step(
                "record",
                "Everything can be taken back with 'undo'.",
                ready=lambda: not workspace.changed_files(self.home),
                work=lambda: write_json(self.home.record, record),
                verify=lambda: self.record() == record,
            ),
        )
        for step in steps:
            step.run(self.terminal.say)
        LOGGER.info("key in file: %s", self.keys.is_file)
        if self.keys.is_file:
            self.terminal.say(
                "  !   This computer has no password store. The key is in a file that only you can"
                " read."
            )

    def _key_is_stored(self, access: Access) -> Callable[[], bool]:
        return lambda: self.keys.load(sorted(access.keys)) == dict(access.keys)

    def _how_to_start(self, tickets: Sequence[str]) -> None:
        if not tickets:
            self.terminal.say(
                "\nConnected, but not ready: Claude can open no ticket yet.\n"
                f"Next: make a test ticket in {self.helpdesk.title}, then run: {command('setup')}"
            )
            return
        self.terminal.say(
            f"\nReady. Start Claude in one of these ways:\n"
            f"  Terminal:            {command('start')}\n"
            f"  VS Code, JetBrains:  open the folder {self.home.workspace}\n"
            f"Then type: Triage ticket {tickets[0]}"
        )

    # ------------------------------------------------------------------ the other commands

    def doctor(self, fix: bool) -> int:
        record = self.record()
        doctor = Doctor(self.terminal, self.home, self.helpdesk, self.keys, record, fix)
        left = doctor.run()
        self.terminal.say(f"\n{left} problem(s) left." if left else "\nEverything works.")
        return 1 if left else 0

    def start(self) -> int:
        self.record()
        program = workspace.claude_program()
        if program is None:
            raise SetupError(
                "Claude Code is not installed", "Install it: https://code.claude.com/docs/en/setup"
            )
        if not workspace.is_new_enough(program):
            raise SetupError(workspace.TOO_OLD.rstrip("."), workspace.UPDATE)
        if workspace.changed_files(self.home):  # also a folder that an older version made
            tickets = settings.read_config(self.home)["mcp"].get("test_ticket_allowlist") or [""]
            workspace.write_workspace(self.home, tickets[0])
            self.terminal.say("The folder for Claude was changed or older. It is repaired.")
        command = workspace.claude_command(self.home, program)
        return subprocess.run(command, cwd=self.home.workspace, check=False).returncode  # noqa: S603

    def undo(self) -> int:
        record = self.home.read_record() or self.record()
        self.terminal.say(
            f"This deletes the stored key and the folder {self.home.folder}\n"
            "with settings, rules and the agent's own records. Notes in tickets stay."
        )
        if not self.terminal.confirm("Delete them?"):
            self.terminal.say("Nothing was deleted.")
            return 0
        if not self.keys.delete(record["key_variables"]):
            raise SetupError(
                "the password store did not delete the key; nothing else was deleted",
                f"Unlock the password store of this computer, then run: {command('undo')}",
            )
        LOGGER.info("removed: keys")
        # If a file cannot be deleted now, the next "undo" does not search for the key again.
        write_json(self.home.record, record | {"key_variables": []})
        if self.keys.may_be_in_store:
            self.terminal.say(
                "  !   The password store of this computer is locked, so it was not searched.\n"
                f"      -> Unlock it and delete what is named '{SERVICE}', if there is something."
            )
        close_log()  # Windows deletes no open file
        try:
            self._delete_files()
        except OSError as error:
            raise SetupError(
                "a file is in use", f"Close Claude and your IDE, then run: {command('undo')}"
            ) from error
        self.terminal.say(
            f"Removed from this computer. {self.helpdesk.title} still accepts the key.\n"
            f"{self.helpdesk.how_to_take_back}\n"
            f"The program is still there. To remove it too, delete {self.home.folder.parent}"
        )
        return 0

    def _delete_files(self) -> None:
        for part in ("workspace", "guide", "data", "log", "settings"):
            if (self.home.folder / part).exists():
                shutil.rmtree(self.home.folder / part)
        self.home.record.unlink()  # last: with it, a stopped removal can be repeated
        if not any(self.home.folder.iterdir()):
            self.home.folder.rmdir()

    def show_log(self) -> int:
        self.terminal.say(str(self.home.log))
        if self.home.log.is_file():
            lines = self.home.log.read_text(encoding="utf-8").splitlines()
            self.terminal.say("\n".join(lines[-LOG_LINES:]))
        return 0


def serve(name: str) -> int:
    """What Claude starts. Only this process gets the key."""
    from saf_mcp_server.server import main as server

    home = Home.of(name)
    if not home.is_set_up:
        raise SetupError("nothing is set up yet", f"Run: {command('setup')}")
    record = json.loads(home.record.read_text(encoding="utf-8"))
    keys = KeyStore(name, home.folder / "settings" / "keys.json").load(record["key_variables"])
    if missing := set(record["key_variables"]) - set(keys):
        raise SetupError(
            f"the key {', '.join(sorted(missing))} is missing in the password store",
            f"Run: {command('doctor --fix')}",
        )
    os.environ.update(keys)
    return server(["--transport", "stdio", "--config", str(home.config)])


def run_guide(app: App) -> int:
    """What Claude starts during the setup."""

    def examine(listener: guide.Listener, fix: bool) -> int:
        doctor = Doctor(listener, app.home, app.helpdesk, app.keys, app.record(), fix)
        return doctor.run()

    helper = guide.Guide(app.home, app.helpdesk.how_to_get_access, examine)
    guide.build_server(helper).run("stdio")
    return 0


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="support-agent",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for name in ("setup", "connect", "doctor", "start", "log", "undo", "serve", "guide"):
        command = commands.add_parser(name)
        command.add_argument("--helpdesk", help="only if several are installed")
        if name == "doctor":
            command.add_argument("--fix", action="store_true", help="repair what is safe")
        if name == "setup":
            way = command.add_mutually_exclusive_group()
            way.add_argument("--with-claude", dest="way", action="store_const", const="claude")
            way.add_argument("--without-claude", dest="way", action="store_const", const="plain")
        if name == "connect":
            command.add_argument("--wait", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def run(options: argparse.Namespace) -> int:
    name = chosen_name(options.helpdesk)
    if options.command == "serve":
        return serve(name)
    app = App(name, Terminal())
    if options.command == "log":
        return app.show_log()
    if options.command in ("setup", "connect", "guide") or app.home.is_set_up:
        open_log(app.home.log)
    if options.command == "setup":
        return app.setup(options.way)
    if options.command == "guide":
        return run_guide(app)
    actions = {"connect": app.connect, "start": app.start, "undo": app.undo}
    if options.command == "doctor":
        return app.doctor(options.fix)
    return actions[options.command]()


def main(argv: Sequence[str] | None = None) -> int:
    options = parse(argv)
    try:
        return run(options)
    except (SetupError, NoAnswer) as error:
        log_error(error)
        next_step = getattr(error, "next_step", f"To go on, run: {command('setup')}")
        print(f"\nsupport-agent: {error}.\nNext: {next_step}", file=sys.stderr)
    except KeyboardInterrupt:
        LOGGER.info("stopped by the person")
        print(f"\nStopped. To go on, run: {command('setup')}", file=sys.stderr)
    except Exception as error:  # noqa: BLE001 - its text could hold a value, so it is not shown
        log_error(error)
        kind = type(error).__name__
        print(
            f"\nsupport-agent: unexpected {kind}.\n"
            f"Next: run the same command again. If it stops here again: {command('log')}",
            file=sys.stderr,
        )
    finally:
        close_log()
        if getattr(options, "wait", False):  # its own window would close with the last words
            input("\nPress Enter to close this window.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
