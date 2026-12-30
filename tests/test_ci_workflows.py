"""Every CI job needs a time limit: without one a job that hangs costs six hours. No checkout keeps
the access token, every skipped test is named and must be allowed, and one job at the end shows the
result of all."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
MAX_MINUTES = 120
PYTEST = re.compile(r"\bpytest\b(?P<arguments>[^\n#]*)")


def jobs(folder: Path) -> Iterator[tuple[str, dict[str, Any]]]:
    files = sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")])
    assert files, f"no workflow files in {folder}"
    for path in files:
        for name, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            yield f"{path.name}: {name}", job


def without_limit(folder: Path) -> list[str]:
    bad = []
    for name, job in jobs(folder):
        limit = job.get("timeout-minutes")
        if type(limit) is not int or not 0 < limit <= MAX_MINUTES:
            bad.append(name)
    return bad


def keeps_the_token(step: dict[str, Any]) -> bool:
    is_checkout = str(step.get("uses", "")).startswith("actions/checkout@")
    return is_checkout and (step.get("with") or {}).get("persist-credentials") is not False


def hides_skipped_tests(step: dict[str, Any]) -> bool:
    """Named with ``-rs``, and red unless ``tests/allowed-skips.toml`` allows it."""
    calls = PYTEST.finditer(str(step.get("run", "")))
    needed = {"-rs", "saf_testkit.allowed_skips", "--allowed-skips", "tests/allowed-skips.toml"}
    return any(needed - set(call["arguments"].split()) for call in calls)


def left_out_of_the_result(path: Path) -> set[str]:
    """Jobs that can fail while ``all-checks`` stays green."""
    found = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
    result = found.pop("all-checks")
    assert result["if"] == "always()", "without it a failed job only skips the result"
    script = result["steps"][-1]["run"]
    assert script.rstrip().endswith("""jq -e 'length > 0 and all(.[]; .result == "success")'""")
    return set(found) ^ set(result["needs"])


def with_a_step(folder: Path, wrong: Any) -> list[str]:
    return [name for name, job in jobs(folder) if any(map(wrong, job.get("steps", [])))]


def test_every_job_has_a_time_limit() -> None:
    assert without_limit(WORKFLOWS) == []


def test_no_checkout_keeps_the_token() -> None:
    assert with_a_step(WORKFLOWS, keeps_the_token) == []


def test_skipped_tests_are_shown_with_their_reason() -> None:
    assert with_a_step(WORKFLOWS, hides_skipped_tests) == []


def test_the_result_waits_for_every_job() -> None:
    assert left_out_of_the_result(WORKFLOWS / "ci.yml") == set()


def test_a_job_that_the_result_leaves_out_is_found(tmp_path: Path) -> None:
    text = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    more = text.replace("\n  all-checks:", "\n  forgotten: {timeout-minutes: 5}\n  all-checks:")
    (tmp_path / "ci.yml").write_text(more, encoding="utf-8")
    assert left_out_of_the_result(tmp_path / "ci.yml") == {"forgotten"}


def test_a_job_without_a_limit_is_found(tmp_path: Path) -> None:
    text = "jobs:\n  good: {timeout-minutes: 5}\n  none: {}\n  huge: {timeout-minutes: 360}\n"
    (tmp_path / "ci.yaml").write_text(text, encoding="utf-8")
    assert without_limit(tmp_path) == ["ci.yaml: none", "ci.yaml: huge"]


def test_a_wrong_step_is_found(tmp_path: Path) -> None:
    text = """jobs:
  good:
    steps:
      - {uses: actions/checkout@v1, with: {persist-credentials: false}}
      - run: >-
          uv run pytest -q -rs -p saf_testkit.allowed_skips
          --allowed-skips tests/allowed-skips.toml
  token: {steps: [{uses: actions/checkout@v1}]}
  text: {steps: [{uses: actions/checkout@v1, with: {persist-credentials: "false"}}]}
  quiet: {steps: [{run: uv run pytest -q}]}
  green: {steps: [{run: uv run pytest -q -rs}]}
"""
    (tmp_path / "ci.yml").write_text(text, encoding="utf-8")
    assert with_a_step(tmp_path, keeps_the_token) == ["ci.yml: token", "ci.yml: text"]
    assert with_a_step(tmp_path, hides_skipped_tests) == ["ci.yml: quiet", "ci.yml: green"]


def test_a_change_of_the_interface_starts_the_connectors_and_a_document_does_not() -> None:
    text = (WORKFLOWS / "connectors.yml").read_text(encoding="utf-8")
    paths = yaml.safe_load(text)[True]["pull_request"]["paths"]  # YAML reads the key "on" as True
    for package in ("adapter-sdk", "storage-sqlite", "mcp-server"):
        assert f"packages/{package}/**" in paths
        assert (WORKFLOWS.parents[1] / "packages" / package).is_dir()
    assert not [path for path in paths if path.startswith(("**", "docs", "*.md"))]
    assert "secrets." not in text


def test_the_newest_python_has_ready_packages() -> None:
    """Without them the job would build them from source and fail in another place."""
    text = (WORKFLOWS / "other-systems.yml").read_text(encoding="utf-8")
    job = yaml.safe_load(text)["jobs"]["test"]
    newest = max(entry["python"] for entry in job["strategy"]["matrix"]["include"])
    tag = "cp" + newest.replace(".", "")
    assert f"-{tag}-{tag}-" in (WORKFLOWS.parents[1] / "uv.lock").read_text(encoding="utf-8")
