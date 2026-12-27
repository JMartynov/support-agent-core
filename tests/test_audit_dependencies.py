"""G-04: holes, "no holes" and "did not run" are three different answers."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest


def _load() -> Any:
    path = Path(__file__).resolve().parents[1] / "scripts" / "audit_dependencies.py"
    spec = importlib.util.spec_from_file_location("audit_dependencies", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


audit = _load()


TODAY = date(2026, 12, 23)
HOLE = {
    "dependency": {"name": "demo", "version": "1.0"},
    "id": "GHSA-demo",
    "summary": "A demo hole",
    "fix_versions": ["1.1"],
}
ENTRY = """[[exception]]
advisory = "GHSA-demo"
package = "demo"
reachable = false
reason = "only used by a test"
owner = "maintainer"
review_until = 2026-12-22
"""


def report(*holes: dict[str, Any], packages: int = 3, adverse: int = 0) -> str:
    summary = {
        "audited_packages": packages,
        "vulnerabilities": len(holes),
        "adverse_statuses": adverse,
    }
    return json.dumps({"summary": summary, "vulnerabilities": list(holes)})


@pytest.fixture
def uv(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Stands in for the uv program: set ``code``, ``out``, ``err`` or ``error``."""
    answer: dict[str, Any] = {"code": 0, "out": report(), "err": "", "error": None}

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        answer.update(command=command, env=options["env"])
        if answer["error"]:
            raise answer["error"]
        return subprocess.CompletedProcess(command, answer["code"], answer["out"], answer["err"])

    monkeypatch.setattr(audit.subprocess, "run", run)
    return answer


def test_no_holes(uv: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert audit.audit(tmp_path, TODAY) == audit.CLEAN
    assert "3 packages, 0 open finding(s)" in capsys.readouterr().out


def test_a_hole_is_shown_with_its_fix(
    uv: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    uv.update(code=1, out=report(HOLE))
    assert audit.audit(tmp_path, TODAY) == audit.HOLES
    assert "GHSA-demo: demo 1.0, fixed in: 1.1. A demo hole" in capsys.readouterr().out


def test_a_bad_package_status_counts(uv: dict[str, Any], tmp_path: Path) -> None:
    uv.update(code=1, out=report(adverse=1))
    assert audit.audit(tmp_path, TODAY) == audit.HOLES


@pytest.mark.parametrize(
    "answer",
    [
        {"code": 2, "out": "", "err": "error: no network"},
        {"code": 0, "out": "not json"},
        {"code": 0, "out": "[]"},
        {"code": 0, "out": report(packages=0)},
        {"code": 0, "out": report(HOLE)},
        {"code": 1, "out": report()},
        {"code": 1, "out": report("text")},  # type: ignore[arg-type]
        {"error": FileNotFoundError("uv")},
        {"error": subprocess.TimeoutExpired("uv", 1)},
    ],
)
def test_everything_else_is_not_run(
    uv: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str], answer: dict[str, Any]
) -> None:
    uv.update(answer)
    assert audit.audit(tmp_path, TODAY) == audit.NOT_RUN
    out = capsys.readouterr().out
    assert out.startswith("NOT RUN: ")
    assert "open finding" not in out


def test_an_exception_holds_until_a_fix_exists_and_warns_when_late(
    uv: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / audit.EXCEPTIONS_FILE).write_text(ENTRY, encoding="utf-8")
    uv.update(code=1, out=report({**HOLE, "fix_versions": []}))
    assert audit.audit(tmp_path, TODAY) == audit.CLEAN
    out = capsys.readouterr().out
    assert "WARNING: review was due on 2026-12-22, owner: maintainer" in out
    assert "covers nothing" not in out
    uv.update(out=report(HOLE))  # now there is a fixed version
    assert audit.audit(tmp_path, TODAY) == audit.HOLES
    assert "covers nothing" in capsys.readouterr().out


@pytest.mark.parametrize("change", [("GHSA-demo", "GHSA-other"), ('"demo"', '"other"')])
def test_an_exception_covers_one_advisory_in_one_package(
    uv: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str], change: tuple[str, str]
) -> None:
    (tmp_path / audit.EXCEPTIONS_FILE).write_text(ENTRY.replace(*change), encoding="utf-8")
    uv.update(code=1, out=report({**HOLE, "fix_versions": None}))
    assert audit.audit(tmp_path, TODAY) == audit.HOLES
    out = capsys.readouterr().out
    assert "covers nothing" in out and "- GHSA-demo: demo 1.0" in out


def test_settings_of_uv_cannot_hide_anything(
    uv: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("UV_NO_DEV", "UV_NO_GROUP", "UV_NO_DEFAULT_GROUPS", "UV_CONFIG_FILE", "UV_KEPT"):
        monkeypatch.setenv(name, "1")
    audit.audit(tmp_path, TODAY)
    assert {"--no-config", "--frozen"} <= set(uv["command"])
    assert not any("ignore" in part for part in uv["command"])
    assert {k for k in uv["env"] if k.startswith("UV_")} >= {"UV_KEPT"}
    assert not set(audit.DROPPED_ENV) & set(uv["env"])


@pytest.mark.parametrize(
    "text",
    [
        ENTRY.replace('owner = "maintainer"\n', ""),
        ENTRY.replace('"maintainer"', '""'),
        ENTRY.replace("2026-12-22", '"soon"'),
        "exception = [1]",
        ENTRY.replace("[[exception]]", "[[exceptions]]"),
        "not toml",
    ],
)
def test_a_wrong_exception_stops_the_audit(uv: dict[str, Any], tmp_path: Path, text: str) -> None:
    (tmp_path / audit.EXCEPTIONS_FILE).write_text(text, encoding="utf-8")
    assert audit.audit(tmp_path, TODAY) == audit.NOT_RUN
    assert "command" not in uv


def test_the_program_ends_with_the_code_of_a_failure(tmp_path: Path) -> None:
    (tmp_path / audit.EXCEPTIONS_FILE).write_text("not toml", encoding="utf-8")
    command = [sys.executable, audit.__file__, "--project", str(tmp_path)]
    done = subprocess.run(command, capture_output=True, text=True)
    assert done.returncode == audit.NOT_RUN
    assert "NOT RUN" in done.stdout
