"""Shared test helpers: one working copy per module, restored after every test (fast on Windows)."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path

import pytest


def sync_tree(src: Path, dst: Path) -> None:
    """Make dst identical to src: delete extra entries, copy missing or changed files."""
    for dirpath, dirnames, filenames in os.walk(dst, topdown=False):
        rel = Path(dirpath).relative_to(dst)
        for name in filenames:
            if not (src / rel / name).is_file():
                (Path(dirpath) / name).unlink()
        for name in dirnames:
            if not (src / rel / name).is_dir():
                shutil.rmtree(Path(dirpath) / name)
    for dirpath, _dirnames, filenames in os.walk(src):
        rel = Path(dirpath).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for name in filenames:
            source, target = Path(dirpath) / name, dst / rel / name
            if not target.is_file() or _stamp(source) != _stamp(target):
                shutil.copy2(source, target)


def _stamp(path: Path) -> tuple[int, int]:
    """Size and modification time; copy2 keeps mtime, so any edit by a test changes the stamp."""
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns


@pytest.fixture(scope="session")
def restore_tree() -> Callable[[Path, Path], None]:
    """Fixture form of sync_tree, so test modules need not import conftest."""
    return sync_tree
