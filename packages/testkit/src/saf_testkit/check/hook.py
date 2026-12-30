"""The check before a push. It is a reminder: ``git push --no-verify`` leaves it out."""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from pathlib import Path

from ..affected.changes import GitError, git, git_folder
from .results import load, tree_of

_MARK = "# written by saf_testkit.check"
_SCRIPT = """#!/bin/sh
{mark}
python="{python}"
if [ ! -x "$python" ]; then
  echo "not pushed: $python is gone. Run: python -m saf_testkit.check --install" >&2
  exit 1
fi
exec "$python" -m saf_testkit.check --before-push
"""
_NOTHING = re.compile(r"0+")


def install(repo: Path) -> str:
    path = git_folder(repo) / "hooks" / "pre-push"
    if path.is_file() and _MARK not in path.read_text("utf-8", errors="replace"):
        raise FileExistsError(f"{path} exists and was written by something else; nothing changed")
    own = git(repo, "config", "--default", "", "--get", "core.hooksPath")
    if own and own[0].strip():
        raise FileExistsError(f"git uses another folder for hooks: {own[0].strip()}")
    python = Path(sys.executable).as_posix()
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        _SCRIPT.format(mark=_MARK, python=python),
        "utf-8",
        newline="\n",
    )
    path.chmod(0o755)
    return str(path)


def _why_not(repo: Path, commit: str) -> str | None:
    try:
        result = load(repo, tree_of(repo, commit))
    except GitError:
        return "is unknown here"
    if result is None:
        return "was not checked"
    return None if result.ok else "did not pass its checks"


def before_push(repo: Path, lines: Iterable[str]) -> list[str]:
    """The reasons against this push. git names each reference in a line: local name, local
    commit, name there, commit there."""
    found = []
    for name, commit, *_ in (line.split() for line in lines if line.strip()):
        if _NOTHING.fullmatch(commit):  # a branch is deleted there
            continue
        why = _why_not(repo, commit)
        if why:
            found.append(f"{name} ({commit[:9]}) {why}")
    return found
