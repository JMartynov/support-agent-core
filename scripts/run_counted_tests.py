"""Run pytest and count the tests that were collected but did not finish (for check_connectors.py).

pytest can end early with exit code 0, for example through ``pytest.exit(..., returncode=0)`` in a
test. Neither the exit code nor the report shows the tests that are then missing.

Usage: python run_counted_tests.py COUNT_FILE [PYTEST ARGS]. Runs in the connector's environment.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest


class Unfinished:
    def __init__(self, count_file: Path) -> None:
        self.count_file = count_file
        self.finished: set[str] = set()

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        if report.when == "teardown":
            self.finished.add(report.nodeid)

    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        collected = {item.nodeid for item in getattr(session, "items", [])}
        self.count_file.write_text(str(len(collected - self.finished)), encoding="utf-8")


if __name__ == "__main__":
    sys.path.pop(0)  # this folder: its files must not hide a module of the connector
    sys.exit(pytest.main(sys.argv[2:], plugins=[Unfinished(Path(sys.argv[1]).resolve())]))
