"""Starts the MCP server as Claude does and asks it one question, without a model."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
from collections.abc import Mapping
from typing import Any

TIMEOUT_SEC = 60.0


class ProbeError(RuntimeError):
    """``code`` is for the log; ``detail`` is only for the screen."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


class Probe:
    def __init__(self, entry: Mapping[str, Any]) -> None:
        self._process = subprocess.Popen(  # noqa: S603 - our own entry of .mcp.json
            [entry["command"], *entry["args"]],
            env={**os.environ, **entry.get("env", {}), "PYTHONUTF8": "1"},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._errors: list[str] = []
        self._number = 0
        for work in (self._read_answers, self._read_errors):
            threading.Thread(target=work, daemon=True).start()

    def _read_answers(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            self._lines.put(line)
        self._lines.put(None)

    def _read_errors(self) -> None:
        assert self._process.stderr is not None
        for line in self._process.stderr:
            self._errors = [*self._errors[-20:], line.strip()]

    def __enter__(self) -> Probe:
        try:
            self._ask(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "support-agent-setup", "version": "1"},
                },
            )
            self._send({"method": "notifications/initialized"})
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._process.kill()
        self._process.wait(timeout=10)

    def tools(self) -> set[str]:
        return {tool["name"] for tool in self._ask("tools/list", {})["tools"]}

    def read_ticket(self, ticket_id: str) -> None:
        call = {"name": "read_ticket", "arguments": {"ticket_id": ticket_id}}
        answer = self._ask("tools/call", call)
        if answer.get("isError"):
            raise ProbeError("ticket_not_read", str(answer["content"][0].get("text", ""))[:300])

    def _send(self, message: Mapping[str, Any]) -> None:
        assert self._process.stdin is not None
        try:
            self._process.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
            self._process.stdin.flush()
        except OSError:
            raise self._stopped() from None

    def _ask(self, method: str, params: Mapping[str, Any]) -> dict[str, Any]:
        self._number += 1
        self._send({"id": self._number, "method": method, "params": params})
        while True:
            try:
                line = self._lines.get(timeout=TIMEOUT_SEC)
            except queue.Empty:
                raise ProbeError("server_silent") from None
            if line is None:
                raise self._stopped()
            answer = json.loads(line)
            if answer.get("id") == self._number and "method" not in answer:
                if "error" in answer:
                    raise ProbeError("server_error", str(answer["error"].get("message", ""))[:300])
                return dict(answer["result"])

    def _stopped(self) -> ProbeError:
        self._process.wait(timeout=10)
        return ProbeError("server_stopped", self._errors[-1] if self._errors else "")
