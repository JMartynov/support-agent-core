"""Did the slow tests run for what is released?

They need a person, a test account or a subscription, so no job on GitHub can run them.
``release-evidence.toml`` names each required suite and, per result, commit and date. Between that
commit and the release only ``PAPER`` may change.
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Sequence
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


def _mistake(entry: dict[str, Any]) -> str | None:
    """An entry that cannot be read always blocks: it may be the failed one."""
    if set(entry) - _KEYS or not isinstance(entry.get("date"), date):
        return "needs suite, commit, result and date"
    if entry.get("result") not in ("passed", "failed"):
        return "needs the result 'passed' or 'failed'"
    commit = entry.get("commit")
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        return "names no whole commit"
    return None


def _is_other_code(root: Path, commit: str) -> str | None:
    if _git(root, "merge-base", "--is-ancestor", commit, "HEAD") is None:
        return "belongs to a commit that is not part of this release"
    changed = _git(root, "diff", "--name-only", "--no-renames", commit, "HEAD")
    if changed is None:
        return "cannot be compared with this release"
    later = sorted(set(changed.split("\n")) - PAPER - {""})
    return f"is older than a change of {later[0]}" if later else None


def _required_then(root: Path, commit: str) -> object:
    """The suites that the tested commit asked for: the list cannot be shortened afterwards."""
    text = _git(root, "show", f"{commit}:{FILE}")
    try:
        return tomllib.loads(text or "").get("required")
    except tomllib.TOMLDecodeError:
        return None


def _by_date(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The oldest first, wherever they stand in the file."""
    return sorted(entries, key=lambda entry: str(entry["date"])[:10])


def _suite(root: Path, entries: list[dict[str, Any]], required: list[Any]) -> str | None:
    """What is wrong with a suite. A failed run of the released code blocks it, unless a later
    passed one says in its ``note`` why it failed."""
    mistake = next(filter(None, map(_mistake, entries)), None)
    if mistake is not None:
        return mistake
    why, failed = "has no result", False
    for entry in _by_date(entries):
        other = _is_other_code(root, entry["commit"])
        if other is not None:
            why = other if why and not failed else why
        elif entry["result"] == "failed":
            why, failed = "did not pass", True
        elif failed and not str(entry.get("note") or "").strip():
            why = "passed after a failed run, and no note says why it had failed"
        elif _required_then(root, entry["commit"]) != required:
            why = "ran for a commit with another list of required suites"
        else:
            why, failed = "", False
    return why or None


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
        why = _suite(root, entries, required)
        if why is not None:
            found.append(f"{FILE}: {suite!r} {why}")
    return found


def main(argv: Sequence[str] | None = None) -> int:
    """For a repository without Python packages, such as the plugin of a helpdesk."""
    parser = argparse.ArgumentParser(description="Did the slow tests run for what is released?")
    parser.add_argument("--root", type=Path, required=True, help="the repository to release")
    found = problems(parser.parse_args(argv).root)
    for line in found:
        print(line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
