"""What a run is, so that ``--resume`` goes on only with the very same run.

A paused run may be resumed only with the same settings (such as the Claude mode, the model and the
replies switch), the same commits of every repository it uses, and the same scenario data and
policies (a hash of their files). Anything else is a new run.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from saf_core.programs import find_program

#: The keys ``run_identity`` sets itself.
OWN_KEYS = {"commits", "data_sha256"}


def run_identity(
    settings: Mapping[str, Any], repos: Mapping[str, Path], data_sha256: str
) -> dict[str, Any]:
    """``settings``: whatever else must be the same (mode, model, replies, scenarios);
    ``repos``: every repository the run uses; ``data_sha256``: ``files_hash`` of its data."""
    if taken := sorted(OWN_KEYS & set(settings)):
        raise ValueError(f"not a setting: {', '.join(taken)}")
    return {
        **settings,
        "commits": {name: commit_of(path) for name, path in sorted(repos.items())},
        "data_sha256": data_sha256,
    }


def differences(stored: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """What differs between the stored identity and this run's (empty: the same run)."""
    return [
        f"{k}: {_shown(stored, k)} then, {_shown(now, k)} now"
        for k in sorted(set(stored) | set(now))
        if k not in stored or k not in now or stored[k] != now[k]
    ]


def _shown(identity: dict[str, Any], key: str) -> str:
    return repr(identity[key]) if key in identity else "not there"


def commit_of(path: Path) -> str:
    """The checked-out commit of the repository holding ``path`` ("unknown" if git cannot
    tell). Uncommitted changes add "+dirty", and so do new files that git does not ignore."""

    program = find_program("git")
    if program is None:
        return "unknown"

    def git(*args: str) -> str | None:
        done = subprocess.run(  # noqa: S603 - fixed git sub-commands
            [program, "-C", str(path), *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        return done.stdout.strip() if done.returncode == 0 else None

    head = git("rev-parse", "HEAD")
    changes = git("status", "--porcelain", "--untracked-files=normal")
    if not head or changes is None:
        return "unknown"
    return head + ("+dirty" if changes else "")


def files_hash(paths: Iterable[Path], root: Path) -> str:
    """One SHA-256 over the names and contents of the files (directories recursively).
    ``root``: the folder the names are relative to, so that another checkout gives the same."""
    digest = hashlib.sha256()
    for file in (f for path in paths for f in _files(path)):
        content = file.read_bytes()
        digest.update(f"{file.relative_to(root).as_posix()}\0{len(content)}\0".encode())
        digest.update(content)
    return digest.hexdigest()


def _files(path: Path) -> list[Path]:
    """A file, or the files of a directory (recursively, without caches), sorted."""
    if not path.is_dir():
        return [path]
    return sorted(p for p in path.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
