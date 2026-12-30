"""The stored results, one file for each content of the repository. They lie in the git folder, so
they never become a part of the project and all worktrees share them."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..affected.changes import GitError, git, git_folder

_FOLDER = "saf-check"
_KEEP = 100


@dataclass(frozen=True)
class Result:
    tree: str
    commit: str
    base: str
    finished: str
    ok: bool
    #: command -> "ok" or "failed"
    steps: dict[str, str]
    tests: str = ""
    skipped: list[str] = field(default_factory=list)
    old_tests: list[str] = field(default_factory=list)
    reason: str | None = None


def tree_of(repo: Path, commit: str = "HEAD") -> str:
    """The content of a commit. The same content under another commit message has the same tree."""
    return git(repo, "rev-parse", "--verify", f"{commit}^{{tree}}")[0].strip()


def is_clean(repo: Path) -> bool:
    return not git(repo, "status", "--porcelain", "-z", "--untracked-files=all")


def _folder(repo: Path) -> Path:
    return git_folder(repo) / _FOLDER


def save(repo: Path, result: Result) -> Path:
    folder = _folder(repo)
    folder.mkdir(exist_ok=True)
    path = folder / f"{result.tree}.json"
    path.write_text(json.dumps(asdict(result), indent=1), "utf-8")
    old = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[_KEEP:]
    for file in old:
        file.unlink(missing_ok=True)
    return path


def load(repo: Path, tree: str) -> Result | None:
    """``None`` also for a file that cannot be read: then the checks run again."""
    try:
        return Result(**json.loads((_folder(repo) / f"{tree}.json").read_text("utf-8")))
    except (OSError, ValueError, TypeError, GitError):
        return None
