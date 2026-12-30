"""Did the slow tests run for what is released?

They need a person, a test account or a subscription, so no job on GitHub can run them.
``release-evidence.toml`` names each required suite and, per result, commit and date. Between that
commit and the release only ``PAPER`` may change.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from datetime import date
from pathlib import Path
from typing import Any

FILE = "release-evidence.toml"
#: What may change after the tests: this file itself, and texts that no program reads.
PAPER = frozenset({FILE, "CHANGELOG.md"})
_COMMIT = re.compile(r"[0-9a-f]{40}")
_KEYS = {"suite", "commit", "result", "date", "note"}


def _git(root: Path, *args: str) -> str | None:
    git = shutil.which("git")
    if git is None:
        return None
    done = subprocess.run(  # noqa: S603 - fixed arguments; the commit is checked before
        [git, "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    return done.stdout if done.returncode == 0 else None


def _problem(root: Path, entry: dict[str, Any]) -> str | None:
    commit = entry.get("commit")
    if set(entry) - _KEYS or not isinstance(entry.get("date"), date):
        return "needs suite, commit, result and date"
    if entry.get("result") != "passed":
        return "did not pass"
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        return "names no whole commit"
    if _git(root, "merge-base", "--is-ancestor", commit, "HEAD") is None:
        return "belongs to a commit that is not part of this release"
    changed = _git(root, "diff", "--name-only", "--no-renames", commit, "HEAD")
    if changed is None:
        return "cannot be compared with this release"
    later = sorted(set(changed.split("\n")) - PAPER - {""})
    return f"is older than a change of {later[0]}" if later else None


def problems(root: Path) -> list[str]:
    try:
        data = tomllib.loads((root / FILE).read_text(encoding="utf-8"))
    except OSError:
        return [f"{FILE} is missing"]
    except tomllib.TOMLDecodeError:
        return [f"{FILE} cannot be read"]
    required, results = data.get("required"), data.get("result", [])
    if not isinstance(required, list) or not required or not isinstance(results, list):
        return [f"{FILE} names no required suite"]
    found = []
    for suite in required:
        entries = [e for e in results if isinstance(e, dict) and e.get("suite") == suite]
        reasons = [_problem(root, entry) for entry in entries]
        if None not in reasons:
            why = reasons[-1] if reasons else "has no result"
            found.append(f"{FILE}: {suite!r} {why}")
    return found
