"""What changed since the base, from git."""

from __future__ import annotations

import subprocess  # nosec B404 - fixed git commands without a shell
from dataclasses import dataclass
from pathlib import Path

from saf_core.programs import find_program


class GitError(RuntimeError):
    """A git command failed, so the change is unknown."""


@dataclass(frozen=True)
class Change:
    path: str  # with "/", from the root of the repository
    deleted: bool = False


def _git(repo: Path, *args: str) -> list[str]:
    program = find_program("git")
    if program is None:
        raise GitError("git was not found in PATH")
    done = subprocess.run(  # noqa: S603
        [program, "-C", str(repo), *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if done.returncode:
        raise GitError(f"git {args[0]} failed in {repo.name}: {done.stderr.strip()[:300]}")
    return [part for part in done.stdout.split("\0") if part]


def git_folder(repo: Path) -> Path:
    """The one folder that all worktrees of a repository share."""
    folder = _git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")[0]
    return Path(folder.strip())


def files(repo: Path) -> list[str]:
    """Every file that git knows or would add."""
    listed = _git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return sorted({name for name in listed if (repo / name).is_file()})


def changes(repo: Path, base: str) -> list[Change]:
    """Commits since the common ancestor with ``base``, uncommitted and new files. A renamed file
    is a deleted and a new one."""
    common = _git(repo, "merge-base", base, "HEAD")[0].strip()
    parts = _git(repo, "diff", "--name-status", "--no-renames", "-z", common, "--")
    found = [Change(n, s == "D") for s, n in zip(parts[::2], parts[1::2], strict=True)]
    new = _git(repo, "ls-files", "-z", "--others", "--exclude-standard")
    return sorted({*found, *(Change(name) for name in new)}, key=lambda c: c.path)
