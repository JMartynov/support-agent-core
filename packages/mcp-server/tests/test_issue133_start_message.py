"""Issue #133: a refused configuration is one sentence on the screen, not a traceback."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from saf_core.reliability.cli import main as saf_cli
from saf_mcp_server import server

SECTIONS = {
    "customer_replies": ["reply", "status", "--reply-id", "r1"],
    "ticket_changes": ["change", "list"],
}


@pytest.fixture(params=sorted(SECTIONS))
def section(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def config(tmp_path: Path, section: str) -> str:
    values = {
        "adapter": {"plugin": "x"},
        "mcp": {"tenant_id": "t", "database": (tmp_path / "mcp.db").as_posix()},
        section: {"test_targets_only": False},
    }
    path = tmp_path / "saf.yaml"
    path.write_text(yaml.safe_dump(values), encoding="utf-8")
    return str(path)


def test_the_server_says_why_it_does_not_start(
    config: str, section: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(server, "load_configured_adapter", lambda _c: object())
    monkeypatch.setattr(server, "refuse_sending_keys", lambda *_: None)
    assert server.main(["--config", config]) == 2
    assert f"{section}.test_targets_only: false is refused" in capsys.readouterr().err


def test_the_command_says_why_it_does_not_start(
    config: str, section: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert saf_cli([*SECTIONS[section], "--config", config]) == 2
    assert f"{section}.test_targets_only: false is refused" in capsys.readouterr().err
