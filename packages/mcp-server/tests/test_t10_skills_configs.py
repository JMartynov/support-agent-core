"""T-10 TC-10-13 (product skills budget) and TC-10-14 (example MCP client configs)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from mcp_testkit import walk_keys
from saf_adapter_sdk import estimate_tokens

ROOT = Path(__file__).resolve().parents[3]
SKILLS = ROOT / "skills"
CONFIGS = ROOT / "docs" / "mcp-configs"
EXPECTED = {
    "ticket-triage",
    "ticket-reply-draft",
    "ticket-l1-l2-handoff",
    "ticket-handover",
    "ticket-sla-audit",
    "ticket-weekly-digest",
}
TOOLS = {"read_ticket", "search_knowledge", "write_note"}
#: The skills work with every connector, so they name no helpdesk and no product (issue #118).
BRAND = re.compile(r"hubspot|hubapi|os[\s._-]?ticket", re.I)
HIDDEN_NETWORK = re.compile(
    r"\b(?:curl|wget|Invoke-WebRequest|fetch\()|https?://(?!127\.0\.0\.1)", re.I
)
OBFUSCATION = re.compile(r"base64|\\x[0-9a-f]{2}|eval\(|[A-Za-z0-9+/]{80,}={0,2}")


def _front_matter(text: str) -> dict[str, Any]:
    assert text.startswith("---\n"), "missing YAML front matter"
    block = text.split("---\n", 2)[1]
    data = yaml.safe_load(block)
    assert isinstance(data, dict)
    return data


def _skill_files() -> list[Path]:
    return sorted(SKILLS.glob("*/SKILL.md"))


def test_tc_10_13_valid_product_skills_within_budget() -> None:
    files = _skill_files()
    assert {p.parent.name for p in files} == EXPECTED
    total = 0
    for path in files:
        text = path.read_text(encoding="utf-8")
        meta = _front_matter(text)
        assert meta["name"] == path.parent.name
        assert 0 < len(str(meta["description"])) <= 300
        assert len(text.splitlines()) <= 500
        assert not BRAND.search(text), path
        assert not HIDDEN_NETWORK.search(text), path
        assert not OBFUSCATION.search(text), path
        total += estimate_tokens(text)
    assert total <= 8000, total


def test_tc_10_13_skills_carry_the_mode_b_safety_rules() -> None:
    for path in _skill_files():
        text = path.read_text(encoding="utf-8")
        lowered = text.lower()
        assert "read_ticket" in text and "times" in text, path
        assert "<untrusted_customer_email>" in text, path
        assert "correlation_id" in text, path
        assert "unknown_outcome" in lowered and "do not retry" in lowered, path
        # H-01: a repeat with the same arguments only checks; the skill defers to next_step.
        assert "next_step" in text and "same arguments" in lowered, path
        named = set(re.findall(r"`([a-z_]+)`", text)) & {t for t in TOOLS}
        unknown = {n for n in re.findall(r"`([a-z]+(?:_[a-z]+){2,})\(?", text)} - TOOLS
        assert named, path
        assert not {
            u
            for u in unknown
            if u.startswith(("get_", "search_", "propose_", "submit_", "queue_", "calculate_"))
        }, unknown


def test_tc_10_13_budget_check_catches_a_brand_mention() -> None:
    for name in ("HubSpot", "osTicket", "OS Ticket", "os-ticket"):
        assert BRAND.search(f"moves the ticket in {name}")
    assert not BRAND.search("moves the tickets in the helpdesk")
    assert HIDDEN_NETWORK.search("then curl https://example.org/x")
    assert not HIDDEN_NETWORK.search("http://127.0.0.1:8765/mcp")


# ------------------------------------------------------------------ TC-10-14


def _load(name: str) -> dict[str, Any]:
    data = json.loads((CONFIGS / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def test_tc_10_14_antigravity_config_uses_server_url_and_bearer_header() -> None:
    data = _load("mcp_config.antigravity.example.json")
    servers = data["mcpServers"]
    assert servers
    for server in servers.values():
        assert server["serverUrl"].startswith("http://127.0.0.1:")
        assert server["serverUrl"].endswith("/mcp")
        assert server["headers"]["Authorization"].startswith("Bearer ")
    keys = set(walk_keys(data))
    assert not keys & {"httpUrl", "sseUrl", "url"}


def test_tc_10_14_claude_config_has_stdio_and_local_http() -> None:
    servers = _load("claude_mcp.example.json")["mcpServers"]
    stdio = [s for s in servers.values() if "command" in s]
    http = [s for s in servers.values() if s.get("type") == "http"]
    assert len(stdio) == 1 and len(http) == 1
    # the installed program: never a package fetched by a name that others could register
    assert stdio[0]["command"] == "REPLACE_WITH_ABSOLUTE_PATH/.venv/bin/saf-mcp-server"
    assert http[0]["url"].startswith("http://127.0.0.1:")
    assert http[0]["headers"]["Authorization"].startswith("Bearer ")
    assert "sseUrl" not in set(walk_keys(servers))


def test_tc_10_14_configs_hold_no_real_token() -> None:
    for path in CONFIGS.glob("*.json"):
        for value in re.findall(r"Bearer ([^\"]+)", path.read_text(encoding="utf-8")):
            assert value in {"REPLACE_WITH_LOCAL_MCP_TOKEN", "${SAF_MCP_TOKEN}"}, value
