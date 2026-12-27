#!/usr/bin/env python3
"""Look for known holes in the locked packages of a repository (ticket G-04).

Runs ``uv audit`` on the lock file. Exit code 0: no known holes. 1: holes found. 2: NOT RUN
(no network, another version of uv, a broken lock or exceptions file). NOT RUN is never shown as
"no holes". ``uv audit`` is experimental, so every answer that is not understood is NOT RUN.

Exceptions are in ``security_exceptions.toml`` next to the lock file, and only there: settings of uv
that hide holes are not used. An exception holds for one advisory in one package, and only until a
fixed version exists. A late review date and an exception that nothing needs are warnings.

    [[exception]]
    advisory = "GHSA-xxxx-xxxx-xxxx"
    package = "name"
    reachable = false
    reason = "why the hole does not matter here, or what reduces it"
    owner = "role or team"
    review_until = 2027-01-31

Usage: python scripts/audit_dependencies.py [--project PATH]
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
EXCEPTIONS_FILE = "security_exceptions.toml"
FIELDS: dict[str, type] = {
    "advisory": str,
    "package": str,
    "reachable": bool,
    "reason": str,
    "owner": str,
    "review_until": date,
}
CLEAN, HOLES, NOT_RUN = 0, 1, 2
TIMEOUT_SEC = 120
#: Would make the audit smaller without a trace in the result.
DROPPED_ENV = ("UV_NO_DEV", "UV_NO_GROUP", "UV_NO_DEFAULT_GROUPS", "UV_CONFIG_FILE")


class NotRun(Exception):
    """The audit gave no answer that can be trusted."""


def load_exceptions(project: Path) -> list[dict[str, Any]]:
    path = project / EXCEPTIONS_FILE
    if not path.is_file():
        return []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NotRun(f"{EXCEPTIONS_FILE} cannot be read: {exc}") from None
    entries = data.pop("exception", [])
    if data or not isinstance(entries, list):
        raise NotRun(f"{EXCEPTIONS_FILE}: only [[exception]] entries are allowed")
    for number, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict) or set(entry) != set(FIELDS):
            raise NotRun(f"{EXCEPTIONS_FILE}: entry {number} needs exactly {', '.join(FIELDS)}")
        for name, kind in FIELDS.items():
            if type(entry[name]) is not kind or entry[name] == "":
                raise NotRun(f"{EXCEPTIONS_FILE}: entry {number} has a wrong {name}")
    return entries


def run_audit(project: Path) -> dict[str, Any]:
    # --no-config: [tool.uv.audit] or uv.toml could hide holes
    command = ["uv", "audit", "--no-config", "--frozen", "--preview-features", "audit-command"]
    command += ["--output-format", "json", "--project", str(project)]
    env = {k: v for k, v in os.environ.items() if k not in DROPPED_ENV}
    try:
        done = subprocess.run(
            command,
            cwd=project,
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NotRun(f"uv audit did not finish: {type(exc).__name__}") from None
    if done.returncode not in (CLEAN, HOLES):
        last = (done.stderr.strip().splitlines() or ["no message"])[-1].strip()
        raise NotRun(f"uv audit ended with code {done.returncode}: {last}")
    return understand(done.returncode, done.stdout)


def understand(code: int, output: str) -> dict[str, Any]:
    """The report, if exit code and content agree."""
    try:
        report = json.loads(output)
        summary = report["summary"]
        packages = int(summary["audited_packages"])
        found = int(summary["vulnerabilities"]) + int(summary["adverse_statuses"])
        listed = len(report["vulnerabilities"])
    except (ValueError, KeyError, TypeError):
        raise NotRun("the report of uv audit has an unknown form") from None
    if packages < 1:
        raise NotRun("uv audit looked at no package")
    if (code == CLEAN) != (found == 0) or listed != int(summary["vulnerabilities"]):
        raise NotRun("exit code and report of uv audit do not agree")
    return dict(report)


def excused(hole: dict[str, Any], entry: dict[str, Any]) -> bool:
    return (
        hole.get("id") == entry["advisory"]
        and hole.get("dependency", {}).get("name") == entry["package"]
        and not hole.get("fix_versions")
    )


def describe(report: dict[str, Any], exceptions: Sequence[dict[str, Any]]) -> list[str]:
    """One line for each finding that no exception covers."""
    lines = []
    for hole in report["vulnerabilities"]:
        if any(excused(hole, entry) for entry in exceptions):
            continue
        package = hole.get("dependency", {})
        fixed = ", ".join(hole.get("fix_versions") or []) or "no fixed version"
        lines.append(
            f"{hole.get('id')}: {package.get('name')} {package.get('version')}, "
            f"fixed in: {fixed}. {hole.get('summary') or ''}".rstrip()
        )
    if report["summary"]["adverse_statuses"]:
        lines.append(f"packages with a bad status: {report['summary']['adverse_statuses']}")
    return lines


def audit(project: Path, today: date) -> int:
    try:
        exceptions = load_exceptions(project)
        report = run_audit(project)
        holes = describe(report, exceptions)
    except NotRun as exc:
        print(f"NOT RUN: {exc}")
        return NOT_RUN
    except (AttributeError, TypeError):
        print("NOT RUN: the report of uv audit has an unknown form")
        return NOT_RUN
    for entry in exceptions:
        reach = "reachable" if entry["reachable"] else "not reachable"
        print(f"exception: {entry['advisory']} in {entry['package']} ({reach}): {entry['reason']}")
        if entry["review_until"] < today:
            print(f"WARNING: review was due on {entry['review_until']}, owner: {entry['owner']}")
        if not any(excused(hole, entry) for hole in report["vulnerabilities"]):
            print("WARNING: this exception covers nothing: solved, fixed version exists, or a typo")
    print(f"{report['summary']['audited_packages']} packages, {len(holes)} open finding(s)")
    for line in holes:
        print(f"- {line}")
    return HOLES if holes else CLEAN


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Look for known holes in the locked packages.")
    parser.add_argument("--project", type=Path, default=REPO, help="folder with uv.lock")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")  # a reason may have letters the console lacks
    return audit(args.project.resolve(), datetime.now(UTC).date())


if __name__ == "__main__":
    sys.exit(main())
