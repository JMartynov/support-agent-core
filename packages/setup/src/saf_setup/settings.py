"""Writes the settings files of the MCP server."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from importlib import resources
from typing import Any

import yaml

from .home import Home, write_text

HEAD = """\
# Written by 'support-agent setup'. It is safe to edit. A new setup writes it again and keeps the
# file before as saf.yaml.before.
"""
SWITCH = """\
# The switch for the whole agent. false: it writes nothing more, without a restart.
default:
  ai_enabled: true
"""


def config_of(
    home: Home, adapter: Mapping[str, Any], scopes: Sequence[str], tickets: Sequence[str]
) -> dict[str, Any]:
    """Replies to customers and changes of tickets are not in here, so they are off."""
    return {
        "adapter": {"plugin": home.name, "settings": dict(adapter)},
        "core": {
            "knowledge_visibility": "internal",
            "policy_files": [home.policy.as_posix()],
            "kill_switch_file": home.switch.as_posix(),
        },
        "mcp": {
            "tenant_id": f"{home.name.replace('-', '_')}_test",
            "acl_scopes": list(scopes),
            "staff_ref": "engineer_1",
            "database": (home.data / "saf_mcp.sqlite").as_posix(),
            "test_ticket_allowlist": list(tickets),
            "ticket_search": {"enabled": True},
        },
    }


def write_settings(home: Home, config: Mapping[str, Any], rules: Mapping[str, Any]) -> None:
    """The person's own rules and the switch are kept; only missing files are made."""
    home.data.mkdir(parents=True, exist_ok=True)
    if not home.policy.exists():
        text = resources.files(__package__).joinpath("policy.yaml").read_text("utf-8")
        extra = yaml.safe_dump(dict(rules), sort_keys=False, allow_unicode=True) if rules else ""
        write_text(home.policy, text + ("\n" + extra if extra else ""))
    if not home.switch.exists():
        write_text(home.switch, SWITCH)
    text = HEAD + yaml.safe_dump(dict(config), sort_keys=False, allow_unicode=True)
    if home.config.exists() and (before := home.config.read_text(encoding="utf-8")) != text:
        write_text(home.config.with_name(f"{home.config.name}.before"), before)
    write_text(home.config, text)


def read_config(home: Home) -> dict[str, Any]:
    data = yaml.safe_load(home.config.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("adapter"), dict):
        raise ValueError("the settings file has no part 'adapter'")
    return data
