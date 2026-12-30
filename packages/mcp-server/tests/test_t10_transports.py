"""Transport tests: Streamable HTTP security and stdio integrity."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from mcp_testkit import CLEAN, FAKE_TOKEN, Harness
from saf_mcp_server.auth import BearerTokenVerifier, McpConfigError
from saf_mcp_server.http_security import check_bind
from saf_mcp_server.server import HttpBinding, build_http_app, parse_args

HERE = Path(__file__).resolve().parent
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-11-25",
        "capabilities": {},
        "clientInfo": {"name": "t10-test", "version": "0"},
    },
}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def http_server(tmp_path: Path) -> Iterator[str]:
    h = Harness(tmp_path, [CLEAN])
    port = _free_port()
    app = build_http_app(h.server, BearerTokenVerifier(FAKE_TOKEN), HttpBinding(port=port))
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


# ------------------------------------------------------------------


def test_tc_10_11_evil_origin_is_forbidden(http_server: str) -> None:
    headers = {**HEADERS, "Origin": "https://evil.example", "Authorization": f"Bearer {FAKE_TOKEN}"}
    response = httpx.post(f"{http_server}/mcp", json=INIT, headers=headers, timeout=10)
    assert response.status_code == 403


def test_tc_10_11_missing_or_wrong_token_is_unauthorised(http_server: str) -> None:
    missing = httpx.post(f"{http_server}/mcp", json=INIT, headers=HEADERS, timeout=10)
    wrong = httpx.post(
        f"{http_server}/mcp",
        json=INIT,
        headers={**HEADERS, "Authorization": "Bearer " + "FAKE_" + "wrong" + "_token" * 4},
        timeout=10,
    )
    assert missing.status_code == 401 and wrong.status_code == 401
    assert missing.headers.get("www-authenticate", "").lower().startswith("bearer")


def test_tc_10_11_foreign_host_header_is_forbidden(http_server: str) -> None:
    headers = {**HEADERS, "Authorization": f"Bearer {FAKE_TOKEN}", "Host": "rebind.example:80"}
    response = httpx.post(f"{http_server}/mcp", json=INIT, headers=headers, timeout=10)
    assert response.status_code == 403


def test_tc_10_11_valid_token_and_local_origin_reach_the_server(http_server: str) -> None:
    port = http_server.rsplit(":", 1)[1]
    headers = {
        **HEADERS,
        "Authorization": f"Bearer {FAKE_TOKEN}",
        "Origin": f"http://127.0.0.1:{port}",
    }
    response = httpx.post(f"{http_server}/mcp", json=INIT, headers=headers, timeout=10)
    assert response.status_code == 200, response.text
    assert "support-agent-framework" in response.text


def test_another_address_needs_the_switch() -> None:
    """One address, not 0.0.0.0: that one is also refused for another reason."""
    with pytest.raises(McpConfigError, match="refusing to listen on 192.0.2.10"):
        check_bind("192.0.2.10", allow_non_loopback=False)


def test_tc_10_11_default_bind_is_loopback() -> None:
    args = parse_args(["--transport", "http"])
    assert args.host == "127.0.0.1" and args.port == 8765 and args.allow_non_loopback is False
    with pytest.raises(McpConfigError):
        check_bind("0.0.0.0", allow_non_loopback=False)  # noqa: S104 - the case under test
    assert check_bind("127.0.0.1", allow_non_loopback=False) == []
    warnings = check_bind("192.0.2.10", allow_non_loopback=True)
    assert warnings and "loopback" in warnings[0]


def test_tc_10_11_token_is_compared_in_constant_time_and_has_a_minimum() -> None:
    verifier = BearerTokenVerifier(FAKE_TOKEN)
    assert verifier.verify(f"Bearer {FAKE_TOKEN}") and verifier.verify(f"bearer {FAKE_TOKEN}")
    assert not verifier.verify(None) and not verifier.verify(FAKE_TOKEN)
    assert not verifier.verify(f"Basic {FAKE_TOKEN}")
    with pytest.raises(McpConfigError):
        BearerTokenVerifier("short")
    with pytest.raises(McpConfigError):
        BearerTokenVerifier.from_env("SAF_MCP_TEST_TOKEN_UNSET", {})
    source = (HERE.parent / "src" / "saf_mcp_server" / "auth.py").read_text(encoding="utf-8")
    assert "hmac.compare_digest" in source


# ------------------------------------------------------------------


def _rpc(message: dict[str, Any]) -> bytes:
    return (json.dumps(message) + "\n").encode()


def _exchange(
    tmp_path: Path, requests: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str], str]:
    """Send the requests one by one; every stdout line must parse as JSON-RPC."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(  # noqa: S603 - fixed argv: this interpreter and a test file
        [sys.executable, str(HERE / "stdio_fake_server.py"), str(tmp_path / "stdio.db")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=HERE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    responses: list[dict[str, Any]] = []
    for message in requests:
        proc.stdin.write(_rpc(message))
        proc.stdin.flush()
        responses += [json.loads(proc.stdout.readline())] if "id" in message else []
    rest, stderr = proc.communicate(timeout=30)  # closes stdin itself -> server exits
    return responses, rest.decode().splitlines(), stderr.decode()


def test_tc_10_12_stdio_stdout_is_pure_json_rpc(tmp_path: Path) -> None:
    requests: list[dict[str, Any]] = [
        INIT,
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "read_ticket",
                "arguments": {"ticket_id": "t_clean"},
            },
        },
    ]
    responses, rest, stderr = _exchange(tmp_path, requests)
    stdout_lines = [json.dumps(r) for r in responses] + [ln for ln in rest if ln.strip()]
    assert all(json.loads(line)["jsonrpc"] == "2.0" for line in stdout_lines)
    assert [r["id"] for r in responses] == [1, 2, 3]
    tools = responses[1]["result"]["tools"]
    assert len(tools) == 3
    call = responses[2]["result"]
    assert call["isError"] is False and call["structuredContent"]["ticket_id"] == "t_clean"
    err = stderr
    assert "Support Agent Framework MCP server" in err  # the banner went to stderr
    assert "Support Agent Framework MCP server" not in "\n".join(stdout_lines)
