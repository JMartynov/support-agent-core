"""A made-up helpdesk for the driver tests: the SDK's ``FakeAdapter`` as an installed plugin.

The MCP server of a session is its own process, so the plugin is written into a folder (a module
and its ``dist-info``) that only this process gets on its ``PYTHONPATH``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml
from saf_adapter_sdk.version import SDK_API_MAJOR
from saf_testkit import driver

PLUGIN = "testkit_fake"
MODULE = "saf_testkit_fake_plugin"
MODULE_TEXT = f"""\
from saf_adapter_sdk.fake_adapter import FakeAdapter, sample_tickets

SAF_SDK_API_MAJOR = {SDK_API_MAJOR}


def create_adapter(config):
    return FakeAdapter(tickets=sample_tickets())
"""


@dataclass(frozen=True)
class Helpdesk:
    folder: Path
    ticket: str = "t1"

    @property
    def server_env(self) -> dict[str, str]:
        return {"PYTHONPATH": str(self.folder)}

    def config(self, agent: str) -> Path:
        """``saf.<agent>.yaml``: every session has its own MCP database."""
        data = {
            "adapter": {"plugin": PLUGIN, "settings": {}},
            "mcp": {
                "tenant_id": "tenant_test",
                "acl_scopes": ["support"],
                "staff_ref": agent,
                "database": f"saf_mcp.{agent}.sqlite",
            },
        }
        path = self.folder / f"saf.{agent}.yaml"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return path


def install(folder: Path) -> Helpdesk:
    dist = folder / f"{MODULE}-0.0.1.dist-info"
    dist.mkdir(parents=True)
    (folder / f"{MODULE}.py").write_text(MODULE_TEXT, encoding="utf-8")
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {MODULE}\nVersion: 0.0.1\n", encoding="utf-8"
    )
    (dist / "entry_points.txt").write_text(
        f"[saf.adapters]\n{PLUGIN} = {MODULE}:create_adapter\n", encoding="utf-8"
    )
    return Helpdesk(folder)


def _cli_available() -> bool:
    try:
        driver.cli_path()
    except FileNotFoundError:
        return False
    return True


needs_cli = pytest.mark.skipif(not _cli_available(), reason="bundled Claude Code CLI missing")
