"""Every local check of a repository, with a stored result."""

from __future__ import annotations

import argparse
import os
import subprocess  # nosec B404 - commands of the repository's own settings, without a shell
import sys
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from ..affected.changes import GitError, git
from ..affected.cli import choose, show, show_every_character, variables
from ..affected.project import load as load_project
from ..affected.run import Outcome, outcome, own_code_first
from . import hook, results, settings
from .old_tests import touched

#: A result against another base may leave tests out, so it is no answer before a push.
_BASE = "origin/main"


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m saf_testkit.check", description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(), help="the repository (default: here)")
    parser.add_argument("--base", default=_BASE, help="compare with this commit or branch")
    parser.add_argument("--reason", help="why existing tests were deleted or changed")
    parser.add_argument("--parts", type=int, default=6, help="test processes side by side")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--install", action="store_true", help="ask for a result before each push")
    group.add_argument("--before-push", action="store_true", help="used by git before a push")
    return parser.parse_args(argv)


def _step(repo: Path, command: str, environment: dict[str, str]) -> bool:
    words = settings.arguments(command)
    if words is None:
        print(f"FAILED  {command}: the program is missing", flush=True)
        return False
    done = subprocess.run(  # noqa: S603
        words,
        cwd=repo,
        env={**os.environ, **environment},
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    ok = done.returncode == 0
    print(f"{'ok    ' if ok else 'FAILED'}  {command}", flush=True)
    if not ok:
        print("\n".join([*done.stdout.splitlines()[-40:], *done.stderr.splitlines()[-20:]]))
    return ok


def _tests(repo: Path, base: str, parts: int) -> tuple[Outcome, str]:
    selection, changed = choose(repo, base)
    show(selection, changed)
    names = sorted(selection.tests)
    title = f"{len(names)} of {selection.total} test files"
    if not names:
        return Outcome(True, []), title
    return outcome(repo, names, max(1, parts), variables(selection)), title


def _old_tests(repo: Path, base: str, reason: str | None) -> tuple[list[str], bool]:
    found = touched(repo, base, load_project(repo).in_test_folder)
    for line in found:
        print(f"existing test {line}")
    ok = not found or bool(reason and reason.strip())
    if not ok:
        print('FAILED  say why with --reason "..."')
    return found, ok


def check(repo: Path, arguments: argparse.Namespace) -> int:
    wanted = settings.load(repo)
    tree, clean = results.tree_of(repo), results.is_clean(repo)
    old, explained = _old_tests(repo, arguments.base, arguments.reason)
    with ThreadPoolExecutor(4) as pool:
        own = own_code_first(repo)
        passed = list(pool.map(lambda command: _step(repo, command, own), wanted.commands))
    steps = {c: "ok" if ok else "failed" for c, ok in zip(wanted.commands, passed, strict=True)}
    tested, title = Outcome(True, []), "not used here"
    if wanted.affected_tests:
        tested, title = _tests(repo, arguments.base, arguments.parts)
        steps["affected tests"] = "ok" if tested.ok else "failed"
    ok = explained and tested.ok and all(passed)
    if not clean or not results.is_clean(repo) or results.tree_of(repo) != tree:
        print("not stored: there are changes without a commit")
        return 0 if ok else 1
    if arguments.base != _BASE:
        print(f"not stored: compared with {arguments.base}, not with {_BASE}")
        return 0 if ok else 1
    result = results.Result(
        tree=tree,
        commit=git(repo, "rev-parse", "HEAD")[0].strip(),
        base=git(repo, "merge-base", arguments.base, "HEAD")[0].strip(),
        finished=datetime.now(UTC).isoformat(timespec="seconds"),
        ok=ok,
        steps=steps,
        tests=title,
        skipped=tested.skipped,
        old_tests=old,
        reason=arguments.reason if old else None,
    )
    results.save(repo, result)
    _print(result)
    return 0 if ok else 1


def _print(result: results.Result) -> None:
    """The text for the pull request."""
    print(f"\n{'PASSED' if result.ok else 'FAILED'}  commit {result.commit[:9]}, {result.finished}")
    print(f"tests: {result.tests}, {len(result.skipped)} skipped")
    for line in result.skipped:
        print(f"  skipped {line}")
    if result.old_tests:
        print(f"existing tests changed: {len(result.old_tests)}. Reason: {result.reason}")


def _before_push(repo: Path) -> int:
    problems = hook.before_push(repo, sys.stdin)
    for problem in problems:
        print(f"not pushed: {problem}", file=sys.stderr)
    if problems:
        print("Run: python -m saf_testkit.check", file=sys.stderr)
    return 1 if problems else 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _arguments(argv)
    show_every_character()
    repo = arguments.repo.resolve()
    try:
        if arguments.install:
            print(f"written: {hook.install(repo)}")
            return 0
        return _before_push(repo) if arguments.before_push else check(repo, arguments)
    except (GitError, settings.SettingsError, FileExistsError) as error:
        print(f"cannot check: {error}", file=sys.stderr)
        return 2
