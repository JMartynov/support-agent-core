"""The workflows start for every part that they test, and no job stops before it can be done."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / ".github" / "workflows"
#: Packages that no connector uses. A new package is tested with the connectors until it is here.
NOT_USED = {"evals"}


def _read(name: str) -> dict[Any, Any]:
    found = yaml.safe_load((FOLDER / name).read_text(encoding="utf-8"))
    assert isinstance(found, dict)
    return found


def test_every_package_that_connectors_use_starts_their_tests() -> None:
    paths = set(_read("connectors.yml")[True]["pull_request"]["paths"])  # "on" is read as True
    packages = {p.parent.name for p in (ROOT / "packages").glob("*/pyproject.toml")} - NOT_USED
    assert {f"packages/{name}/**" for name in packages} - paths == set()


def test_the_jobs_with_all_tests_have_time_for_them() -> None:
    assert _read("ci.yml")["jobs"]["python"]["timeout-minutes"] >= 95  # 66 is 70 % of 95
    assert _read("release.yml")["jobs"]["build"]["timeout-minutes"] >= 95
