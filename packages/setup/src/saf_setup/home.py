"""Where one installation keeps its files."""

from __future__ import annotations

import json
import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HOME_VARIABLE = "SUPPORT_AGENT_HOME"
#: Set by the start script of the installer: how this person calls the program.
COMMAND_VARIABLE = "SUPPORT_AGENT_COMMAND"
#: Set by this program when several helpdesks are installed: each command must name the one meant.
HELPDESK_VARIABLE = "SUPPORT_AGENT_HELPDESK"
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")


def command(words: str) -> str:
    """What the person has to type, so that it can be copied."""
    program = os.environ.get(COMMAND_VARIABLE) or "support-agent"
    if any(char in program for char in " &()'"):  # "&" starts a quoted program in PowerShell
        program = f'& "{program}"' if os.name == "nt" else shlex.quote(program)
    helpdesk = os.environ.get(HELPDESK_VARIABLE)
    return f"{program} {words} --helpdesk {helpdesk}" if helpdesk else f"{program} {words}"


def base_folder() -> Path:
    chosen = os.environ.get(HOME_VARIABLE)
    return Path(chosen).resolve() if chosen else Path.home() / "support-agent"


@dataclass(frozen=True)
class Home:
    """``name`` is the name of the connector: one installation for each helpdesk."""

    name: str
    folder: Path

    @classmethod
    def of(cls, name: str) -> Home:
        if not _NAME.fullmatch(name):
            raise ValueError("this is no name of a helpdesk connector")
        return cls(name, base_folder() / name)

    @property
    def config(self) -> Path:
        return self.folder / "settings" / "saf.yaml"

    @property
    def policy(self) -> Path:
        return self.folder / "settings" / "policy.yaml"

    @property
    def switch(self) -> Path:
        return self.folder / "settings" / "kill_switch.yaml"

    @property
    def data(self) -> Path:
        return self.folder / "data"

    @property
    def workspace(self) -> Path:
        """The folder that the person opens with Claude, in a terminal or in an IDE."""
        return self.folder / "workspace"

    @property
    def log(self) -> Path:
        return self.folder / "log" / "setup.log"

    @property
    def record(self) -> Path:
        return self.folder / "installed.json"

    @property
    def is_set_up(self) -> bool:
        return bool(self.read_record().get("finished"))

    def read_record(self) -> dict[str, Any]:
        """What the setup made. Empty: nothing. Without ``finished``: it was stopped halfway."""
        if not self.record.is_file():
            return {}
        return dict(json.loads(self.record.read_text(encoding="utf-8")))


def write_text(file: Path, text: str) -> None:
    """All or nothing: a stopped setup leaves no half file."""
    file.parent.mkdir(parents=True, exist_ok=True)
    fresh = file.with_name(file.name + ".new")
    fresh.write_text(text, encoding="utf-8", newline="\n")
    fresh.replace(file)


def write_json(file: Path, data: Any) -> None:
    write_text(file, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
