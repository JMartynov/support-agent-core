"""Run test files in parts side by side."""

from __future__ import annotations

import os
import subprocess  # nosec B404 - starts pytest of this interpreter without a shell
import sys
import tempfile
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .project import load
from .times import expected, read_report, read_skips, save_times

#: A test that checks every module one by one may leave out those that are not listed here.
MODULES_VARIABLE = "SAF_AFFECTED_MODULES"
_NOTHING_COLLECTED = 5


def split(times: Mapping[str, float], parts: int) -> list[list[str]]:
    """Parts of about the same duration; the longest files come first."""
    groups: list[list[str]] = [[] for _ in range(max(1, min(parts, len(times))))]
    for test in sorted(times, key=lambda t: (-times[t], t)):
        min(groups, key=lambda group: (sum(times[t] for t in group), len(group))).append(test)
    return groups


def _lines(output: str) -> list[str]:
    """The failures and errors, without the progress."""
    lines = output.splitlines()
    start = next((i for i, s in enumerate(lines) if s.startswith("=") and "passed" not in s), None)
    return lines[start:] if start is not None else lines[-40:]


@dataclass(frozen=True)
class _Part:
    number: int
    tests: list[str]
    folder: Path

    @property
    def report(self) -> Path:
        return self.folder / f"{self.number}.xml"

    def run(self, repo: Path, variables: Mapping[str, str]) -> tuple[bool, str]:
        start = time.monotonic()
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        command += [f"--basetemp={self.folder / str(self.number)}", f"--junitxml={self.report}"]
        done = subprocess.run(  # noqa: S603
            [*command, *self.tests],
            cwd=repo,
            env=_environment(variables),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        ok = done.returncode in (0, _NOTHING_COLLECTED)
        last = _summary(done.stdout)
        took = f"{len(self.tests)} files, {time.monotonic() - start:.0f} s"
        line = f"part {self.number}: {'ok' if ok else 'FAILED'}, {took}: {last}"
        return ok, line if ok else "\n".join([line, *_lines(done.stdout), done.stderr.strip()])


def own_code_first(repo: Path) -> dict[str, str]:
    """The tests import the packages of this checkout, also when another one is installed: a
    worktree often borrows the environment of the first checkout."""
    folders = [str(folder) for folder in load(repo).source_folders()]
    path = [*folders, *filter(None, [os.environ.get("PYTHONPATH")])]
    return {"PYTHONPATH": os.pathsep.join(path)} if path else {}


def _environment(variables: Mapping[str, str]) -> dict[str, str]:
    """Without a list of modules that is left over in the shell: it would shorten a full run."""
    return {k: v for k, v in os.environ.items() if k != MODULES_VARIABLE} | dict(variables)


def _summary(output: str) -> str:
    """The last line of pytest with the numbers."""
    lines = [line for line in output.splitlines() if " in " in line] or ["no result"]
    return lines[-1].strip("= ")


def _usual(repo: Path, times: Mapping[str, float]) -> dict[str, float]:
    """Without the files that run fewer cases for the affected modules: their time is too short."""
    return {t: s for t, s in times.items() if MODULES_VARIABLE not in (repo / t).read_text("utf-8")}


@dataclass(frozen=True)
class Outcome:
    ok: bool
    skipped: list[str]


def run(
    repo: Path,
    tests: list[str],
    parts: int,
    variables: Mapping[str, str] | None = None,
) -> int:
    """0 when every part passed, otherwise 1."""
    return 0 if outcome(repo, tests, parts, variables).ok else 1


def outcome(
    repo: Path,
    tests: list[str],
    parts: int,
    variables: Mapping[str, str] | None = None,
) -> Outcome:
    groups = split(expected(repo, tests), parts)

    more = {**own_code_first(repo), **(variables or {})}

    def one(part: _Part) -> bool:
        ok, text = part.run(repo, more)
        print(text, flush=True)
        return ok

    with (
        tempfile.TemporaryDirectory(prefix="saf-aff-", ignore_cleanup_errors=True) as folder,
        ThreadPoolExecutor(len(groups)) as pool,
    ):
        started = [_Part(n, group, Path(folder)) for n, group in enumerate(groups, 1)]
        results = list(pool.map(one, started))
        times = [read_report(part.report, part.tests) for part in started]
        save_times(repo, _usual(repo, {t: s for found in times for t, s in found.items()}))
        skipped = sorted({skip for part in started for skip in read_skips(part.report)})
    return Outcome(all(results), skipped)
