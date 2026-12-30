"""The repository boundaries of this checkout, as they are now. Runs with every selection of tests.

That the script finds each kind of mistake is proven in test_repo_boundaries.py.
"""

from __future__ import annotations

import importlib
import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]
WORKSPACE = REPO.parent
SIBLINGS = [
    "saf-adapter-hs",
    "adapter-osticket",
    "osticket-ai-bridge",
]
PACKAGES = [
    "saf_adapter_sdk",
    "saf_storage_sqlite",
    "saf_core",
    "saf_mcp_server",
    "saf_evals",
    "saf_ticket_sim",
    "saf_testkit",
]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_repo_boundaries", REPO / "scripts" / "check_repo_boundaries.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


B = _load()


@pytest.fixture(scope="module")
def report() -> Any:
    return B.check(REPO, WORKSPACE)


def test_tc_02_01_structure_and_boundaries_are_valid(report: Any) -> None:
    assert report.ok, report.errors
    assert "support-agent-core" in report.checked


@pytest.mark.parametrize("module", PACKAGES)
def test_tc_02_02_workspace_packages_import(module: str) -> None:
    expected = "0.8.0" if module == "saf_adapter_sdk" else "0.1.0"  # adapter API 2.5
    assert importlib.import_module(module).__version__ == expected


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
@pytest.mark.parametrize("name", [".env", "agent.db-wal", "state/run_manifest_1.json"])
def test_tc_02_03_runtime_files_are_git_ignored(name: str) -> None:
    repos = [REPO, *(WORKSPACE / s for s in SIBLINGS if (WORKSPACE / s / ".gitignore").is_file())]
    for repo in repos:
        if repo.name == "osticket-ai-bridge" and name != ".env":
            continue  # the PHP bridge has no Python runtime state
        result = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", name], cwd=repo, check=False
        )
        assert result.returncode == 0, f"{name} is not ignored in {repo.name}"


def test_tc_02_07_licences_match_expectations(report: Any) -> None:
    assert not {"LICENSE_MISSING", "LICENSE_MISMATCH"} & {e["code"] for e in report.errors}
    assert "MIT License" in (REPO / "LICENSE").read_text(encoding="utf-8")
