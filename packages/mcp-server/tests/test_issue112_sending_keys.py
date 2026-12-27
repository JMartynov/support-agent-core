"""Core #112: no sending key in the MCP server's process. Real start over stdio, own process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import traceback
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from saf_adapter_sdk import AdapterError
from saf_adapter_sdk.fake_extras import FakeFullAdapter
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_mcp_server.auth import McpConfigError
from saf_mcp_server.sending_keys import refuse_sending_keys

RENAMED = "MY_OWN_ACTION_KEY"
VALUE = "FAKE_value_of_the_sending_key"
MODULE = """
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_adapter_sdk.version import SDK_API_MAJOR as SAF_SDK_API_MAJOR

class Named(FakeReplyAdapter):
    def __init__(self, names):
        super().__init__()
        self.names = tuple(names)

    def sending_key_variables(self):
        return self.names

def create_adapter(config):
    return Named(config["names"]) if "names" in config else FakeAdapter()
"""
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    dist = tmp_path / "saf_named-0.0.1.dist-info"
    dist.mkdir()
    (tmp_path / "saf_named.py").write_text(MODULE, encoding="utf-8")
    (dist / "METADATA").write_text("Metadata-Version: 2.1\nName: saf_named\nVersion: 0.0.1\n")
    (dist / "entry_points.txt").write_text("[saf.adapters]\nnamed = saf_named:create_adapter\n")
    return tmp_path


def _start(
    folder: Path, settings: Mapping[str, object], *args: str, **variables: str
) -> subprocess.CompletedProcess[str]:
    mcp = {"tenant_id": "t", "acl_scopes": ["support"], "database": "mcp.sqlite"}
    config = {"adapter": {"plugin": "named", "settings": dict(settings)}, "mcp": mcp}
    path = folder / "saf.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    search = os.pathsep.join(filter(None, [str(folder), os.environ.get("PYTHONPATH")]))
    return subprocess.run(  # noqa: S603 - fixed argv: this interpreter and our own server
        [sys.executable, "-m", "saf_mcp_server.server", "--config", str(path), *args],
        input=json.dumps(INIT) + "\n",
        env={**os.environ, "PYTHONPATH": search, **variables},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )


def test_the_server_starts_without_the_key(folder: Path) -> None:
    done = _start(folder, {"names": [RENAMED]}, OTHER_KEY=VALUE)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.splitlines()[0])["result"]["serverInfo"]


@pytest.mark.parametrize("transport", ["stdio", "http"])
def test_the_server_refuses_to_start_with_the_key(folder: Path, transport: str) -> None:
    names = {"names": ["SAF_NOT_SET", RENAMED]}
    done = _start(folder, names, "--transport", transport, **{RENAMED: VALUE})
    assert done.returncode == 2 and done.stdout == ""
    assert RENAMED in done.stderr and "SAF_NOT_SET" not in done.stderr
    assert VALUE not in done.stderr
    assert not (folder / "mcp.sqlite").exists()  # refused before anything was opened


def test_a_connector_that_only_reads_starts_as_before(folder: Path) -> None:
    done = _start(folder, {}, OTHER_KEY=VALUE)
    assert done.returncode == 0, done.stderr


class _RepliesOnly(FakeReplyAdapter):
    sending_key_variables = None  # type: ignore[assignment]


class _ChangesOnly(FakeFullAdapter):
    sending_key_variables = None  # type: ignore[assignment]
    send_customer_reply = None  # type: ignore[assignment]


class _NamesNothing(FakeReplyAdapter):
    def sending_key_variables(self) -> tuple[str, ...]:
        return ()


@pytest.mark.parametrize("adapter", [_RepliesOnly, _ChangesOnly, _NamesNothing])
def test_a_connector_that_can_act_must_name_its_keys(adapter: type[FakeReplyAdapter]) -> None:
    with pytest.raises(McpConfigError, match="does not name the variables of its keys"):
        refuse_sending_keys(adapter(), {})


def test_every_variable_that_is_set_is_named() -> None:
    adapter = FakeReplyAdapter()
    (name,) = adapter.sending_key_variables()
    refuse_sending_keys(adapter, {})
    refuse_sending_keys(adapter, {name: ""})  # an empty variable holds no key
    with pytest.raises(McpConfigError, match=name):
        refuse_sending_keys(adapter, {name: " "})


@pytest.mark.parametrize("wrong", [(VALUE,), VALUE.upper()])
def test_a_faulty_answer_stops_the_start_and_is_not_shown(wrong: Any) -> None:
    adapter = FakeReplyAdapter()
    adapter.sending_key_variables = lambda: wrong  # type: ignore[method-assign]
    with pytest.raises(McpConfigError) as refused:
        refuse_sending_keys(adapter, {})
    assert VALUE not in str(refused.value) and VALUE.upper() not in str(refused.value)


@pytest.mark.parametrize("error", [ValueError, AdapterError])
def test_the_text_of_an_error_is_not_shown(
    monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    def fails(_self: object) -> tuple[str, ...]:
        raise error(VALUE)

    monkeypatch.setattr(FakeReplyAdapter, "sending_key_variables", fails)
    with pytest.raises(McpConfigError, match=error.__name__) as refused:
        refuse_sending_keys(FakeReplyAdapter(), {})
    assert VALUE not in "".join(traceback.format_exception(refused.value))
