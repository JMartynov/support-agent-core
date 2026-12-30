"""Take the most important protections out, one at a time, and expect their test to fail.

    python -m saf_testkit.protections [--list] [--only NAME]

It works on a copy in a temporary folder. ``tests/protections.toml`` names each protection, the text
that is replaced and the test. By hand before a release: a test that passes without its protection
proves nothing any more.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, fields
from pathlib import Path

LIST = Path("tests") / "protections.toml"
_LEFT_OUT = shutil.ignore_patterns(
    ".git", ".venv", "node_modules", "__pycache__", ".*_cache", "dist", "state", "*.sqlite*"
)
SECONDS = 180


class ListError(Exception):
    """The list does not fit to the code."""


@dataclass(frozen=True)
class Protection:
    name: str
    file: str
    find: str
    replace: str
    test: str


def read(root: Path) -> list[Protection]:
    entries = tomllib.loads((root / LIST).read_text(encoding="utf-8")).get("protection", [])
    names = {field.name for field in fields(Protection)}
    for entry in entries:
        if set(entry) != names:
            raise ListError(f"{entry.get('name', '?')}: needs exactly {', '.join(sorted(names))}")
    found = [Protection(**entry) for entry in entries]
    if not found or len({one.name for one in found}) != len(found):
        raise ListError("no protection, or one name twice")
    for one in found:
        _without(root, one)
    return found


def _without(root: Path, one: Protection) -> str:
    text = (root / one.file).read_text(encoding="utf-8")
    if text.count(one.find) != 1:
        raise ListError(f"{one.name}: its text is not exactly once in {one.file}")
    return text.replace(one.find, one.replace)


def _pytest(copy: Path, test: str) -> str:
    """``passed``, ``failed``, or anything else: a test that breaks before its first assertion,
    for example in a fixture, says nothing about the protection."""
    sources = [str(path) for path in sorted(copy.glob("packages/*/src")) or [copy / "src"]]
    before = os.environ.get("PYTHONPATH", "")
    paths = os.pathsep.join([*sources, *filter(None, [before])])
    command = [sys.executable, "-m", "pytest", "-q", "-x", "-rfE", "-p", "no:cacheprovider", test]
    try:
        done = subprocess.run(  # noqa: S603 - our own interpreter and a test of this repository
            command,
            cwd=copy,
            env={**os.environ, "PYTHONPATH": paths, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
            timeout=SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "no end"
    if done.returncode == 0:
        return "passed"
    lines = done.stdout.decode(errors="replace").splitlines()
    is_failure = any(line.startswith("FAILED ") for line in lines)
    is_error = any(line.startswith("ERROR ") for line in lines)
    return "failed" if is_failure and not is_error else f"broken, code {done.returncode}"


def trial(root: Path, one: Protection) -> str:
    """Empty when the test passes with the protection and fails without it, else the problem."""
    with tempfile.TemporaryDirectory(prefix="saf-protection-", ignore_cleanup_errors=True) as made:
        copy = Path(made) / "copy"
        shutil.copytree(root, copy, ignore=_LEFT_OUT)
        found = _pytest(copy, one.test)
        if found != "passed":
            return f"its test does not pass even with the protection ({found})"
        (copy / one.file).write_text(_without(root, one), encoding="utf-8", newline="\n")
        found = _pytest(copy, one.test)
    if found == "passed":
        return "its test PASSES WITHOUT the protection"
    return "" if found == "failed" else f"its test did not run without the protection ({found})"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="saf_testkit.protections", description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--list", action="store_true", help="only show the protections")
    parser.add_argument("--only", help="the name of one protection")
    args = parser.parse_args(argv)
    root = args.repo.resolve()
    try:
        found = [one for one in read(root) if args.only in (None, one.name)]
    except (ListError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"{LIST.as_posix()}: {error}", file=sys.stderr)
        return 2
    if not found:
        print(f"no protection with the name {args.only!r}", file=sys.stderr)
        return 2
    if args.list:
        print("\n".join(f"{one.name}: {one.test}" for one in found))
        return 0
    with ThreadPoolExecutor(3) as pool:
        problems = list(pool.map(lambda one: trial(root, one), found))
    for one, problem in zip(found, problems, strict=True):
        print(f"{'FAILED' if problem else 'ok':<7} {one.name}: {problem or one.test + ' failed'}")
    return 1 if any(problems) else 0


if __name__ == "__main__":
    raise SystemExit(main())
