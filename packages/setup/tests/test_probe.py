"""The question to the server, asked to small real programs."""

from __future__ import annotations

import sys

import pytest
from saf_setup.probe import Probe, ProbeError

SERVER = """
import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" not in message:
        continue
    results = {
        "initialize": {},
        "tools/list": {"tools": [{"name": "read_ticket"}]},
        "tools/call": {"isError": True, "content": [{"type": "text", "text": "not allowed"}]},
    }
    answer = {"jsonrpc": "2.0", "id": message["id"], "result": results[message["method"]]}
    print(json.dumps(answer), flush=True)
"""


def test_tools_and_a_refused_ticket() -> None:
    with Probe({"command": sys.executable, "args": ["-c", SERVER]}) as server:
        assert server.tools() == {"read_ticket"}
        with pytest.raises(ProbeError) as refused:
            server.read_ticket("1")
    assert (refused.value.code, refused.value.detail) == ("ticket_not_read", "not allowed")


def test_a_server_that_stops_says_why() -> None:
    program = "import sys; print('the reason', file=sys.stderr); sys.exit(2)"
    with (
        pytest.raises(ProbeError) as stopped,
        Probe({"command": sys.executable, "args": ["-c", program]}),
    ):
        pass
    assert stopped.value.code == "server_stopped"
