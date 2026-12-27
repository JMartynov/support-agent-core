"""H-01: the MCP server on the T-14 ``OrgKillSwitch`` (hot reload, fail closed) and
``SAF_AI_ENABLED`` (off only) — H01-TC-17."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, TENANT, Harness, settings
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core import OrgKillSwitch
from saf_core.config import KillSwitch, load_config
from saf_mcp_server import server
from saf_mcp_server.auth import load_mcp_section

PROPOSE = "write_note:draft"
GOOD_PROPOSAL = {
    "triage": {"topic": "connectivity_dns", "summary": "SRV lookup fails."},
    "draft": {"text": "Please check the DNS SRV record."},
}
STAMP = 1_000_000


def _kill_file(path: Path, enabled: bool) -> None:
    """Same size for on and off ("true " / "false"), same mtime: only the content changes."""
    flag = "true " if enabled else "false"
    path.write_text(f"default:\n  ai_enabled: {flag}\n", encoding="utf-8")
    os.utime(path, (STAMP, STAMP))


def _propose(h: Harness) -> dict[str, Any]:
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t_clean"})
    args = {
        "ticket_id": "t_clean",
        "content": GOOD_PROPOSAL,
        "correlation_id": bundle["correlation_id"],
    }
    return h.ok(PROPOSE, args)


def _queue(h: Harness) -> dict[str, Any]:
    args = {
        "ticket_id": "t_clean",
        "reason": "HITL_PAUSE",
        "content": {"summary": "SRV lookup fails."},
    }
    return h.ok("write_note:handover", args)


def _with_file(tmp_path: Path, enabled: bool, env: dict[str, str]) -> tuple[Harness, Path]:
    path = tmp_path / "kill_switch.yaml"
    _kill_file(path, enabled)
    h = Harness(tmp_path, [CLEAN])
    h.backend.kill_switch = OrgKillSwitch(path, env=lambda: env)
    return h, path


def test_h01_tc_17_same_size_same_mtime_edit_is_seen(tmp_path: Path) -> None:
    h, path = _with_file(tmp_path, True, {})
    assert h.backend.ai_enabled() is True
    _kill_file(path, False)
    out = _propose(h)
    assert out["status"] == "BLOCKED" and out["reasons"] == ["kill_switch"]
    assert h.adapter.post_calls == 0


def test_h01_tc_17_missing_or_invalid_file_fails_closed(tmp_path: Path) -> None:
    h, path = _with_file(tmp_path, True, {})
    path.write_text("default: [not, a, mapping\n", encoding="utf-8")
    assert _propose(h)["status"] == "BLOCKED"
    path.unlink()
    assert h.backend.ai_enabled() is False


@pytest.mark.parametrize("value", ["false", "0", "off", "no"])
def test_h01_tc_17_env_turns_ai_off_with_a_file(tmp_path: Path, value: str) -> None:
    h, _ = _with_file(tmp_path, True, {"SAF_AI_ENABLED": value})
    assert _propose(h)["status"] == "BLOCKED"
    queued = _queue(h)  # the human hand-off still works, without the model's summary
    assert queued["status"] == "QUEUED" and "summary_withheld_kill_switch" in queued["reasons"]


def test_h01_tc_17_env_turns_ai_off_without_a_file(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    h.backend.environ = lambda: {"SAF_AI_ENABLED": "false"}
    assert h.backend.kill_switch is None
    assert _propose(h)["status"] == "BLOCKED"
    h.backend.environ = lambda: {"SAF_AI_ENABLED": "true"}
    assert h.backend.ai_enabled() is True


def test_h01_tc_17_env_can_never_turn_ai_on(tmp_path: Path) -> None:
    h, _ = _with_file(tmp_path, False, {"SAF_AI_ENABLED": "true"})
    assert _propose(h)["status"] == "BLOCKED"
    off = settings(kill_switch=KillSwitch(tenants={TENANT: {"ai_enabled": False}}))
    (tmp_path / "b").mkdir()
    h2 = Harness(tmp_path / "b", [CLEAN], core=off)
    h2.backend.environ = lambda: {"SAF_AI_ENABLED": "true"}
    assert h2.backend.ai_enabled() is False


def test_h01_tc_17_build_backend_uses_the_org_kill_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _kill_file(tmp_path / "kill_switch.yaml", True)
    cfg = tmp_path / "saf.yaml"
    db = (tmp_path / "mcp.sqlite").as_posix()
    cfg.write_text(
        "core:\n  kill_switch_file: kill_switch.yaml\n"
        f"mcp:\n  tenant_id: {TENANT}\n  staff_ref: staff_1\n  database: '{db}'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(server, "load_configured_adapter", lambda _c: FakeAdapter(tickets=[]))
    config = load_config(cfg, env={})
    backend = server.build_backend(config, load_mcp_section(config))
    assert isinstance(backend.kill_switch, OrgKillSwitch)
    assert backend.kill_switch.path == tmp_path / "kill_switch.yaml"
