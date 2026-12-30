"""A pytest plugin: a skipped test makes the run fail, unless a file allows the reason.

A skipped test looks like a passed one in the result, so a check can disappear without anybody
noticing. For the automatic checks:

    pytest -rs -p saf_testkit.allowed_skips --allowed-skips tests/allowed-skips.toml

The file names each reason and why it is accepted; ``on`` limits it to operating systems
(the values of ``sys.platform``):

    [[skip]]
    reason = "is Linux-only"            # a part of the text is enough
    why = "Windows stops a process tree in another way, with tests of its own"
    on = ["win32"]

A run that ends early with exit code 0, for example through ``pytest.exit``, fails too.
An expected failure (``xfail``) is no skip. Without ``--allowed-skips`` the plugin does nothing.
"""

from __future__ import annotations

import sys
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

OPTION = "--allowed-skips"
KEYS = frozenset({"reason", "why", "on"})


@dataclass(frozen=True)
class Allowed:
    reason: str
    on: tuple[str, ...] = ()

    def covers(self, text: str, platform: str) -> bool:
        return self.reason in text and (not self.on or platform in self.on)


def read_allowed(path: Path) -> list[Allowed]:
    """``ValueError`` for a file that says less than it seems to, such as a misspelt key."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = data.get("skip", [])
    if set(data) - {"skip"} or not isinstance(entries, list):
        raise ValueError("only [[skip]] entries are known")
    return [_entry(entry) for entry in entries]


def _entry(entry: Any) -> Allowed:
    if not isinstance(entry, dict) or set(entry) - KEYS:
        raise ValueError(f"an entry has only the keys {', '.join(sorted(KEYS))}: {entry}")
    for key in ("reason", "why"):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            raise ValueError(f"an entry needs a text for {key!r}: {entry}")
    systems = entry.get("on", [])
    if not isinstance(systems, list) or not all(s and isinstance(s, str) for s in systems):
        raise ValueError(f"'on' is a list of systems: {entry}")
    if "on" in entry and not systems:
        raise ValueError(f"'on' names no system: {entry}")
    return Allowed(entry["reason"], tuple(systems))


class SkipGuard:
    def __init__(self, allowed: Sequence[Allowed], platform: str = sys.platform) -> None:
        self.allowed = allowed
        self.platform = platform
        self.refused: list[str] = []
        self.finished: set[str] = set()
        self.unfinished = 0

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when == "teardown":
            self.finished.add(report.nodeid)
        if not hasattr(report, "wasxfail"):
            self._look_at(report)

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """A whole file can skip itself, before it has a single test."""
        self._look_at(report)

    def _look_at(self, report: pytest.TestReport | pytest.CollectReport) -> None:
        if not report.skipped:
            return
        found = report.longrepr
        reason = str(found[2]) if isinstance(found, tuple) else str(found)
        if not any(entry.covers(reason, self.platform) for entry in self.allowed):
            self.refused.append(f"{report.nodeid}: {reason}")

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        if not session.config.option.collectonly:
            items = {item.nodeid for item in getattr(session, "items", [])}
            self.unfinished = len(items - self.finished)
        if (self.refused or self.unfinished) and session.exitstatus == pytest.ExitCode.OK:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        if self.unfinished:
            text = f"{self.unfinished} test(s) did not finish: this run FAILED"
            terminalreporter.section(text, red=True)
        if not self.refused:
            return
        terminalreporter.section("skipped without permission: this run FAILED", red=True)
        for line in self.refused:
            terminalreporter.write_line(line)


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(OPTION, metavar="FILE", help="fail for every skip that FILE does not allow")


def pytest_configure(config: pytest.Config) -> None:
    file = config.getoption(OPTION)
    if file is None:
        return
    try:
        allowed = read_allowed(config.invocation_params.dir / file)
    except (OSError, ValueError) as exc:  # a broken TOML file is a ValueError, too
        raise pytest.UsageError(f"{OPTION} {file}: {exc}") from None
    config.pluginmanager.register(SkipGuard(allowed), "saf-skip-guard")
