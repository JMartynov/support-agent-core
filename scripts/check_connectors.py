#!/usr/bin/env python3
"""Run the tests of the connectors against this working copy of the core.

Connectors are the folders next to this repository whose ``pyproject.toml`` registers an entry
point in the group ``saf.adapters``. A folder ``adapter-*`` without one is named, too, and counts as
not tested. Before its tests run, each one must be free of uncommitted changes and must import the
core from this working copy. Exit code 0 only when every chosen connector was tested and passed; no
connector at all is a failure. A skipped test is a failure too, because a test may skip itself when
the core has lost what it needs; only the reasons in ``ALLOWED_SKIPS`` are accepted. No network is
needed: whether a copy is behind its remote is NOT checked, commit and age are shown instead.

Usage: python scripts/check_connectors.py [--allow-dirty] [--only NAME] [--minutes N]
                                           [-- PYTEST ARGS]

``--minutes`` is the time limit for the tests of each connector. Tests that are stopped by it are
"NOT TESTED", even if none had failed until then.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import os
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OLD_AFTER_DAYS = 7
#: For git and for the question where a connector imports the core from.
TIMEOUT_SEC = 1800
STOP_SEC = 30.0
#: For the tests of one connector: 24 minutes measured, more than 30 on a busy computer.
TEST_MINUTES = 90.0
MAX_MINUTES = 24 * 60
INTERFACE = "saf_adapter_sdk"
ENTRY_POINTS = "saf.adapters"
UV = ("uv", "run", "--frozen")
PYTHON = (*UV, "python")
RUNNER = REPO / "scripts" / "run_counted_tests.py"
#: Reasons for a skip that do not depend on the core (a part of the text is enough).
ALLOWED_SKIPS = ("is Linux-only",)
#: Would change what is tested, or from where, without a trace in the result.
DROPPED_ENV = ("VIRTUAL_ENV", "PYTHONPATH", "PYTEST_ADDOPTS")
#: Packages of the core: a connector needs the interface, the others only if it uses them.
ORIGIN_CODE = """
import importlib.util
for name in ("saf_adapter_sdk", "saf_core", "saf_storage_sqlite"):
    spec = importlib.util.find_spec(name)
    print(name, spec.origin if spec else "", sep="\\t")
"""


class Refused(Exception):
    """The connector was not tested; the message says why."""


def _run(
    command: Sequence[str], cwd: Path, *, show: bool = False, limit_sec: float = TIMEOUT_SEC
) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k not in DROPPED_ENV and not k.startswith("GIT_")}
    pipe = None if show else subprocess.PIPE
    try:
        child = subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            encoding="utf-8",
            errors="replace",
            stdout=pipe,
            stderr=pipe,
            start_new_session=sys.platform != "win32",
        )
    except OSError as exc:
        raise Refused(f"{command[0]} did not start: {type(exc).__name__}") from None
    try:
        out, err = child.communicate(timeout=limit_sec)
    except subprocess.TimeoutExpired:
        left = "" if _stop_tree(child) else " and could not be stopped"
        raise Refused(f"{command[0]} did not finish in {limit_sec:g} seconds{left}") from None
    except BaseException:
        _stop_tree(child)
        raise
    if child.returncode and not show:
        last = (err.strip().splitlines() or ["no message"])[-1]
        raise Refused(f"{' '.join(command[:3])} failed: {last}")
    return child.returncode, out or ""


def _stop_tree(child: subprocess.Popen[str]) -> bool:
    """Stop the program and everything that it started (``uv`` starts Python). Not reached on
    Linux: a program that was started in a session of its own. ``False``: still running."""
    if sys.platform == "win32":
        # By its full path: Windows would also start a file of this name in the current folder.
        system = os.environ.get("SYSTEMROOT", r"C:\Windows")
        taskkill = rf"{system}\System32\taskkill.exe"
        subprocess.run([taskkill, "/T", "/F", "/PID", str(child.pid)], capture_output=True)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGKILL)
    try:
        child.wait(timeout=STOP_SEC)
    except subprocess.TimeoutExpired:
        return False
    return True


def state(repo: Path, now: float) -> tuple[str, bool]:
    """Commit with age as text, and whether there are uncommitted changes."""
    commit, seconds = _run(["git", "log", "-1", "--format=%h %ct"], repo)[1].split()
    dirty = bool(_run(["git", "status", "--porcelain"], repo)[1].strip())
    days = int((now - int(seconds)) // 86400)
    old = ", OLD: check its remote" if days > OLD_AFTER_DAYS else ""
    return f"{commit}, {days} day(s) old{old}" + (", UNCOMMITTED CHANGES" if dirty else ""), dirty


def check_origin(connector: Path, core: Path) -> None:
    out = _run([*PYTHON, "-c", ORIGIN_CODE], connector)[1]
    packages = core.resolve() / "packages"
    found = set()
    for line in out.splitlines():
        name, _, origin = line.partition("\t")
        if not origin and name != INTERFACE:
            continue  # not installed there
        if not origin or not Path(origin).resolve().is_relative_to(packages):
            raise Refused(f"it imports {name} from {origin or 'nowhere'}, not from {packages}")
        found.add(name)
    if INTERFACE not in found:
        raise Refused(f"the origin of {INTERFACE} is unknown")


def run_tests(
    connector: Path, pytest_args: Sequence[str], limit_sec: float = TEST_MINUTES * 60
) -> str:
    """``passed``, or what is wrong. Reads the report of pytest: exit code 0 hides skips."""
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "report.xml"
        count = Path(folder) / "unfinished.txt"
        options = ["-q", "-rs", *pytest_args, f"--junitxml={report}"]
        command = [*PYTHON, str(RUNNER), str(count), *options]
        code = _run(command, connector, show=True, limit_sec=limit_sec)[0]
        if code:
            return f"FAILED (pytest code {code})"
        try:
            cases = list(ET.parse(report).getroot().iter("testcase"))  # noqa: S314 - our own file
            unfinished = int(count.read_text(encoding="utf-8"))
        except (OSError, ET.ParseError, ValueError):
            raise Refused("pytest wrote no readable report") from None
    return judge(cases, unfinished)


def judge(cases: Sequence[ET.Element], unfinished: int) -> str:
    """pytest ended with code 0: was really everything tested?"""
    if unfinished:
        return f"FAILED ({unfinished} test(s) did not finish: the run ended early)"
    reasons = skip_reasons(cases)
    wrong = [r for r in reasons if not any(allowed in r for allowed in ALLOWED_SKIPS)]
    if wrong:
        return f"FAILED ({len(wrong)} test(s) or file(s) skipped, reasons above)"
    if len(cases) == len(reasons):
        return "FAILED (no test ran)"
    return "passed"


def skip_reasons(cases: Sequence[ET.Element]) -> list[str]:
    skips = [skip for case in cases for skip in case.iter("skipped")]
    real = [skip for skip in skips if skip.get("type") != "pytest.xfail"]
    return [f"{skip.get('message')} {skip.text}" for skip in real]


def find_connectors(core: Path) -> list[Path]:
    """By what they register, not by their name. A folder that is called like a connector and is
    none stays in the list, so that the result names it instead of leaving it out."""
    folders = (p for p in core.parent.iterdir() if p.is_dir() and p != core)
    return sorted(p for p in folders if p.name.startswith("adapter-") or registers_adapter(p))


def registers_adapter(folder: Path) -> bool:
    try:
        text = (folder / "pyproject.toml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    try:
        groups = tomllib.loads(text).get("project", {}).get("entry-points", {})
    except tomllib.TOMLDecodeError:
        return ENTRY_POINTS in text  # a broken file of a connector must not hide it
    return bool(groups.get(ENTRY_POINTS))


def check(
    core: Path,
    connectors: Sequence[Path],
    *,
    allow_dirty: bool,
    pytest_args: Sequence[str],
    test: Callable[[Path, Sequence[str]], str] = run_tests,
) -> int:
    now = time.time()
    core_state, core_dirty = state(core, now)
    print(f"core: {core_state}", flush=True)
    if not connectors:
        print(f"FAILED: no connector next to {core}")
        return 1
    print(f"connectors: {', '.join(c.name for c in connectors)}", flush=True)
    results = []
    trusted = not core_dirty
    for connector in connectors:
        text = "unknown commit"
        try:
            if not (connector / "pyproject.toml").is_file():
                raise Refused("it has no pyproject.toml")
            text, dirty = state(connector, now)
            if dirty and not allow_dirty:
                raise Refused("it has uncommitted changes (use --allow-dirty to test it anyway)")
            trusted = trusted and not dirty
            check_origin(connector, core)
            result = test(connector, pytest_args)
        except Refused as exc:
            result = f"NOT TESTED: {exc}"
        results.append((connector.name, text, result))
    print(f"\ncore: {core_state}")
    for name, text, result in results:
        print(f"{name}: {result} [{text}]")
    if not trusted:
        print("Uncommitted changes were part of this run: it is no evidence for a commit.")
    if pytest_args:
        print(f"Only a part of the tests: {' '.join(pytest_args)}")
    print("Not checked: whether a copy is behind its remote, and tests that a connector deselects")
    print("by its own settings (see 'deselected' above).")
    return 0 if all(result == "passed" for _, _, result in results) else 1


def _minutes(text: str) -> float:
    with contextlib.suppress(ValueError):
        if 0 < float(text) <= MAX_MINUTES:  # also refuses "nan"
            return float(text)
    raise argparse.ArgumentTypeError(f"more than 0 and at most {MAX_MINUTES} minutes")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Test the connectors against this core.")
    parser.add_argument("--allow-dirty", action="store_true", help="test uncommitted changes too")
    parser.add_argument("--only", action="append", default=[], help="name of one connector")
    parser.add_argument(
        "--minutes",
        type=_minutes,
        default=TEST_MINUTES,
        help=f"time limit for the tests of each connector (default {TEST_MINUTES:g})",
    )
    parser.add_argument("pytest_args", nargs="*", help="after --: arguments for pytest")
    args = parser.parse_args(argv)
    found = find_connectors(REPO)
    unknown = set(args.only) - {p.name for p in found}
    if unknown:
        parser.error(f"not found next to the core: {', '.join(sorted(unknown))}")
    chosen = [p for p in found if not args.only or p.name in args.only]
    code = check(
        REPO,
        chosen,
        allow_dirty=args.allow_dirty,
        pytest_args=args.pytest_args,
        test=functools.partial(run_tests, limit_sec=args.minutes * 60),
    )
    print(f"Time limit for the tests of each connector: {args.minutes:g} minutes (--minutes)")
    left_out = [p.name for p in found if p not in chosen]
    if left_out:
        print(f"Not tested, because of --only: {', '.join(left_out)}")
    return code


if __name__ == "__main__":
    sys.exit(main())
