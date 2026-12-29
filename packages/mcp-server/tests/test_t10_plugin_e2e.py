"""TC-10-09 / AC-10-03 against an installed adapter plugin's emulated helpdesk (opt-in).

The core never names a plugin (ADR-012): the simulation backend and its settings come from the
environment. Two laptops = two MCP backends with separate SQLite databases whose adapters talk to
one emulated helpdesk (two sim-backend instances over the same emulator state).

    SAF_MCP_E2E_SIM_BACKEND=<sim backend name>
    SAF_MCP_E2E_SIM_SETTINGS='{"backend": "emulator", "state_dir": "{tmp}",
                              "emulator_db": "{tmp}/helpdesk.sqlite"}'
    SAF_MCP_E2E_FIXTURES=fixtures/generic_suite_v1.jsonl      (default)
    SAF_MCP_E2E_ACL_SCOPES=support,all                         (default)

``{tmp}`` and ``{root}`` in the settings are replaced by the test's tmp_path and the repo root.
Skipped when the variables are unset or the plugin is not installed (T-10: CI has no plugin).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import call_tool, run_sync, settings
from saf_adapter_sdk import SimBackend, TicketSystemAdapter, list_sim_backends, load_sim_backend
from saf_core import AuthContext
from saf_mcp_server.server import build_server
from saf_mcp_server.service import McpBackend
from saf_storage_sqlite import init_db
from saf_testkit import steps

ROOT = Path(__file__).resolve().parents[3]
NAME = os.environ.get("SAF_MCP_E2E_SIM_BACKEND", "")
pytestmark = pytest.mark.skipif(
    not NAME or NAME not in list_sim_backends(),
    reason="T-10 opt-in: set SAF_MCP_E2E_SIM_BACKEND to an installed simulation backend",
)


def _sim_settings(tmp_path: Path) -> dict[str, Any]:
    raw = os.environ.get("SAF_MCP_E2E_SIM_SETTINGS", "{}")
    raw = raw.replace("{tmp}", tmp_path.as_posix()).replace("{root}", ROOT.as_posix())
    data = json.loads(raw)
    assert isinstance(data, dict)
    return data


def _laptop(tmp_path: Path, name: str, adapter: TicketSystemAdapter) -> Any:
    scopes = os.environ.get("SAF_MCP_E2E_ACL_SCOPES", "support,all").split(",")
    auth = AuthContext(tenant_id="tenant_e2e", acl_scopes=tuple(scopes), staff_ref=name)
    db = init_db(tmp_path / f"{name}.db", fs_type_detector=lambda _p: "ext4")
    return build_server(McpBackend(adapter=adapter, db=db, settings=settings(), auth=auth))


async def _answer(server: Any, step: str, args: dict[str, Any]) -> dict[str, Any]:
    result = await call_tool(server, *steps.request(step, args))
    assert not result.is_error, result.content
    return steps.answer(step, result.structured_content or {})


async def _scenario(tmp_path: Path) -> dict[str, Any]:
    config = _sim_settings(tmp_path)
    fixtures = ROOT / os.environ.get("SAF_MCP_E2E_FIXTURES", "fixtures/generic_suite_v1.jsonl")
    sim_a: SimBackend = load_sim_backend(NAME, config)
    sim_b: SimBackend = load_sim_backend(NAME, config)
    manifest = await sim_a.seed(fixtures, "t10e2e")
    ticket_id = next(e["id"] for e in manifest.created if e["kind"] == "tickets")
    server_a = _laptop(tmp_path, "engineer_a", sim_a.adapter())
    server_b = _laptop(tmp_path, "engineer_b", sim_b.adapter())
    cids = [
        (await _answer(s, steps.MESSAGES, {"ticket_id": ticket_id}))["correlation_id"]
        for s in (server_a, server_b)
    ]
    proposal = {"draft": {"text": "Please check host, port, firewall and DNS settings."}}
    outs = []
    for server, cid in zip((server_a, server_b), cids, strict=True):
        args = {"ticket_id": ticket_id, "content": proposal, "correlation_id": cid}
        outs.append(await _answer(server, steps.DRAFT, args))
    bundle = await sim_b.adapter().get_ticket_bundle(ticket_id)
    marked = [e for e in bundle.entries if e.correlation_id == cids[0]]
    found = await sim_a.adapter().find_note_by_correlation_id(ticket_id, cids[0])
    await sim_a.cleanup(manifest)
    return {"cids": cids, "outs": outs, "marked": len(marked), "found": found}


def test_tc_10_09_two_laptops_one_note_on_the_plugin_emulator(tmp_path: Path) -> None:
    result = run_sync(_scenario(tmp_path))
    cid_a, cid_b = result["cids"]
    out_a, out_b = result["outs"]
    assert cid_a == cid_b
    assert out_a["status"] == "WRITTEN" and out_a["already_existed"] is False, out_a
    assert out_b["status"] == "WRITTEN" and out_b["already_existed"] is True, out_b
    assert out_a["note_id"] == out_b["note_id"]
    assert result["found"] is not None and result["found"].note_id == out_a["note_id"]
    assert result["marked"] == 1  # exactly one note in the helpdesk carries the correlation id
