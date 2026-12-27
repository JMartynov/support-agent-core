"""Small helps on the person's computer: Claude Code in a new window, and the clipboard. Both can
fail on some systems; then the demo shows what to do by hand."""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from saf_core.programs import find_program

from .workspace import SKILL

#: Claude Code opened from here must use the person's subscription, never a paid key, and must not
#: take this program for its parent.
_NOT_PASSED = (
    "ANTHROPIC_",
    "CLAUDECODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SESSION",
    "CLAUDE_CODE_USE_",
)
#: Keys of a helpdesk or of anything else: Claude does not need them.
_KEYS = ("_TOKEN", "_KEY", "_SECRET", "_PASSWORD", "_PASSPHRASE")
#: The token of the subscription (``claude setup-token``); only handed on to Claude Code.
SIGN_IN = "CLAUDE_CODE_OAUTH_TOKEN"
#: ``clip.exe`` would put an invisible mark before the text: a pasted /command would not work.
_PASTE = (
    "[Console]::InputEncoding = New-Object Text.UTF8Encoding $false; "
    "Set-Clipboard -Value ([Console]::In.ReadToEnd())"
)
_TERMINALS = (("x-terminal-emulator", "-e"), ("gnome-terminal", "--"), ("konsole", "-e"))


def find_claude() -> str | None:
    return find_program("claude", (".exe", ".cmd", ".bat"))


def claude_command() -> list[str]:
    """The prompt comes first: ``--mcp-config`` takes everything that follows it."""
    return ["claude", f"/{SKILL}", "--strict-mcp-config", "--mcp-config", ".mcp.json"]


def by_hand(folder: Path) -> str:
    """Works in PowerShell, cmd, bash and zsh."""
    return f'cd "{folder}"\n{" ".join(claude_command())}'


def paid_ways() -> list[str]:
    """Variables of this window with which Claude Code could leave the subscription."""
    paid = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_")
    return sorted(name for name in os.environ if name.upper().startswith(paid))


def _passed(name: str) -> bool:
    upper = name.upper()
    return upper == SIGN_IN or not (upper.startswith(_NOT_PASSED) or upper.endswith(_KEYS))


def _environment(values: Mapping[str, str]) -> dict[str, str]:
    kept = {k: v for k, v in values.items() if _passed(k)}
    # A program that started this one may have left the person's sign-in out.
    if SIGN_IN not in kept and (own := _of_the_person(SIGN_IN)):
        kept[SIGN_IN] = own
    return kept


def _of_the_person(name: str) -> str:
    """What a new window would have: on Windows, the person's own variables."""
    if sys.platform != "win32":
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            return str(winreg.QueryValueEx(key, name)[0])
    except OSError:
        return ""


def _script(folder: Path, command: list[str]) -> Path:
    """The new window has the variables of the person's own shell: it drops them itself."""
    names = f"^({'|'.join(_NOT_PASSED)})|({'|'.join(_KEYS)})$"
    lines = (
        "#!/bin/sh",
        f"for name in $(env | cut -d= -f1 | grep -E '{names}' | grep -vx {SIGN_IN}); "
        'do unset "$name"; done',
        f"cd {shlex.quote(str(folder))} || exit 1",
        f"exec {shlex.join(command)}",
    )
    script = folder / "start_claude.command"
    script.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    script.chmod(0o700)
    return script


def _starter(folder: Path, program: str) -> list[str] | None:
    command = [program, *claude_command()[1:]]
    if sys.platform == "win32":
        if not program.lower().endswith((".cmd", ".bat")):
            return command
        shell = find_program("cmd")
        return [shell, "/k", *command] if shell else None
    script = _script(folder, command)
    if sys.platform == "darwin":
        opener = find_program("open")
        return [opener, str(script)] if opener else None
    terminals = ((find_program(name), flag) for name, flag in _TERMINALS)
    return next(([found, flag, str(script)] for found, flag in terminals if found), None)


def open_claude(folder: Path) -> bool:
    """``False``: the person has to open it."""
    program = find_claude()
    if program is None:
        return False
    try:
        command = _starter(folder, program)
        if command is None:
            return False
        new_window = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        subprocess.Popen(  # noqa: S603 - the person's own Claude Code
            command, cwd=folder, env=_environment(os.environ), creationflags=new_window
        )
    except OSError:
        return False
    return True


def copy(text: str) -> bool:
    """Puts a text on the clipboard."""
    if sys.platform == "win32":
        ways, data = (
            [["powershell", "-NoProfile", "-NonInteractive", "-Command", _PASTE]],
            text.encode(),
        )
    elif sys.platform == "darwin":
        ways, data = [["pbcopy"]], text.encode()
    else:
        ways, data = [["wl-copy"], ["xclip", "-selection", "clipboard"]], text.encode()
    for way in ways:
        program = find_program(way[0])
        if program is None:
            continue
        try:
            done = subprocess.run(  # noqa: S603 - fixed commands
                [program, *way[1:]], input=data, timeout=10, check=False, capture_output=True
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode == 0:
            return True
    return False
