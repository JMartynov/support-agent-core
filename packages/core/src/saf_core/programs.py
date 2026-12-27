"""Finds another program. Windows, and an empty or relative entry of PATH, would also search the
current folder: a file in a folder that somebody else filled could run under the name of git."""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from pathlib import Path


def find_program(name: str, windows_endings: Sequence[str] = (".exe",)) -> str | None:
    """The full path of the first match in the absolute folders of PATH."""
    endings = windows_endings if sys.platform == "win32" else ("",)
    folders = [Path(entry) for entry in os.environ.get("PATH", "").split(os.pathsep)]
    files = (f / f"{name}{ending}" for f in folders if f.is_absolute() for ending in endings)
    return next((str(file) for file in files if _is_program(file)), None)


def windows_program(name: str) -> str | None:
    """A program of Windows itself, by its full path: it is there even when PATH is cut short."""
    file = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32", f"{name}.exe")
    return str(file) if _is_program(file) else None


def _is_program(file: Path) -> bool:
    return os.path.exists(file) and not os.path.isdir(file) and os.access(file, os.X_OK)
