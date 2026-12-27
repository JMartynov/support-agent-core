"""Every CI job needs a time limit: without one a job that hangs costs six hours (ticket G-04)."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
MAX_MINUTES = 120


def without_limit(folder: Path) -> list[str]:
    files = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])
    assert files, f"no workflow files in {folder}"
    bad = []
    for path in files:
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            limit = job.get("timeout-minutes")
            if type(limit) is not int or not 0 < limit <= MAX_MINUTES:
                bad.append(f"{path.name}: {name}")
    return bad


def test_every_job_has_a_time_limit() -> None:
    assert without_limit(WORKFLOWS) == []


def test_a_job_without_a_limit_is_found(tmp_path: Path) -> None:
    text = "jobs:\n  good: {timeout-minutes: 5}\n  none: {}\n  huge: {timeout-minutes: 360}\n"
    (tmp_path / "ci.yaml").write_text(text, encoding="utf-8")
    assert without_limit(tmp_path) == ["ci.yaml: none", "ci.yaml: huge"]
