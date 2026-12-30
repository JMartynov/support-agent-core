"""Existing tests that a change deletes or shortens. That can hide an error: it needs a reason."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..affected.changes import changes, git


def touched(repo: Path, base: str, in_test_folder: Callable[[str], bool]) -> list[str]:
    """``deleted: file`` and ``changed: file (N lines gone)``. New files and added lines do not
    count."""
    common = git(repo, "merge-base", base, "HEAD")[0].strip()
    rows = git(repo, "diff", "--numstat", "--no-renames", "-z", common, "--")
    gone = {change.path for change in changes(repo, base) if change.deleted}
    found = []
    for _, removed, path in (row.split("\t", 2) for row in rows):
        if not in_test_folder(path) or removed == "0":
            continue
        lines = "content" if removed == "-" else f"{removed} lines"
        found.append(f"deleted: {path}" if path in gone else f"changed: {path} ({lines} gone)")
    return sorted(found)
