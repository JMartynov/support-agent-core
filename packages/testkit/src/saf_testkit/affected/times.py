"""How long each test file took in the runs before. Kept in the git folder, not in the project."""

from __future__ import annotations

import json
import re
from html import unescape
from pathlib import Path

from .changes import GitError, git_folder

_NAME = "saf-affected-times.json"
#: Written by pytest itself in this run.
_CASE = re.compile(r'<testcase classname="([^"]*)" name=.*? time="([0-9.]+)"')
_SKIPPED = re.compile(
    r'<testcase classname="[^"]*" name="([^"]*)"[^>]*><skipped [^>]*?message="([^"]*)"'
)


def _file(repo: Path) -> Path | None:
    try:
        return git_folder(repo) / _NAME
    except GitError:
        return None


def load_times(repo: Path) -> dict[str, float]:
    path = _file(repo)
    try:
        found = json.loads(path.read_text("utf-8")) if path else {}
    except (OSError, ValueError):
        return {}
    return {str(k): float(v) for k, v in found.items()} if isinstance(found, dict) else {}


def save_times(repo: Path, new: dict[str, float]) -> None:
    path = _file(repo)
    if path and new:
        path.write_text(json.dumps(load_times(repo) | new, indent=1, sort_keys=True), "utf-8")


def read_report(report: Path, tests: list[str]) -> dict[str, float]:
    """Seconds per test file from a JUnit report."""
    names = {test.removesuffix(".py").replace("/", "."): test for test in tests}
    found: dict[str, float] = {}
    text = report.read_text("utf-8") if report.is_file() else ""
    for name, seconds in _CASE.findall(text):
        test = names.get(name) or names.get(name.rpartition(".")[0])
        if test:
            found[test] = found.get(test, 0.0) + float(seconds)
    return {test: round(seconds, 1) for test, seconds in found.items()}


def read_skips(report: Path) -> list[str]:
    """``test: reason`` for each skipped test of a JUnit report."""
    text = report.read_text("utf-8") if report.is_file() else ""
    return [f"{unescape(name)}: {unescape(why)}" for name, why in _SKIPPED.findall(text)]


def expected(repo: Path, tests: list[str]) -> dict[str, float]:
    """The known time of each file; for the others a guess from their size."""
    known = load_times(repo)
    size = {test: float((repo / test).stat().st_size) for test in tests}
    timed = [test for test in tests if test in known]
    rate = sum(known[t] for t in timed) / sum(size[t] for t in timed) if timed else 1.0
    return {test: known.get(test, size[test] * rate) for test in tests}
