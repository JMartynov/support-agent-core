"""What a repository checks: ``[tool.saf-check]`` in ``pyproject.toml``, or ``saf-check.toml``."""

from __future__ import annotations

import shlex
import shutil
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from saf_core.programs import find_program

OWN_FILE = "saf-check.toml"


class SettingsError(ValueError):
    """The repository does not say what to check."""


@dataclass(frozen=True)
class Settings:
    commands: tuple[str, ...]
    #: run the tests that the change affects (``saf_testkit.affected``)
    affected_tests: bool = True


def _table(repo: Path) -> dict[str, Any]:
    own = repo / OWN_FILE
    if own.is_file():
        return tomllib.loads(own.read_text("utf-8"))
    project = repo / "pyproject.toml"
    data = tomllib.loads(project.read_text("utf-8")) if project.is_file() else {}
    found = data.get("tool", {}).get("saf-check", {})
    return found if isinstance(found, dict) else {}


def load(repo: Path) -> Settings:
    table = _table(repo)
    unknown = table.keys() - {"commands", "affected_tests"}
    if unknown:
        raise SettingsError(f"unknown settings: {', '.join(sorted(unknown))}")
    commands = table.get("commands")
    if not isinstance(commands, list) or not commands or not all(map(_is_text, commands)):
        raise SettingsError(
            f"no 'commands' in [tool.saf-check] of pyproject.toml or in {OWN_FILE}: {repo.name}"
        )
    return Settings(tuple(commands), table.get("affected_tests", True) is True)


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _bash() -> str | None:
    """On Windows the ``bash`` of Git: the one in the system folder belongs to another system."""
    git = find_program("git")
    if sys.platform == "win32" and git is not None:
        inside = (folder / "bin" / "bash.exe" for folder in Path(git).parents)
        found = next((path for path in inside if path.is_file()), None)
        return str(found) if found else None
    return shutil.which("bash")


def arguments(command: str) -> list[str] | None:
    """The program with its arguments, without a shell; ``None`` when the program is missing."""
    name, *rest = shlex.split(command)
    if name == "python":
        return [sys.executable, *rest]
    program = _bash() if name == "bash" else find_program(name)
    return [str(program), *rest] if program else None
