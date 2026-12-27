"""A fake Anthropic Messages API on 127.0.0.1 for offline driver tests (no real model call).

It answers ``POST /v1/messages`` with a streamed reply chosen by a ``Script`` and sends the
subscription rate-limit headers the Claude Code CLI turns into ``rate_limit_event``s. Every request
is counted with its arrival time, so a test can prove that nothing reaches the API after a stop.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

Block = dict[str, Any]
#: (request number from 1, request body) -> (content blocks, stop reason)
Script = Callable[[int, dict[str, Any]], tuple[list[Block], str]]

#: Reset times must lie in the future: the CLI ignores a window whose reset has passed, and the
#: billing state then counts as unverified (fixed times broke the tests a day after recording).
_NOW = int(time.time())
_RESET_5H = str(_NOW + 3 * 3600)
_RESET_7D = str(_NOW + 5 * 86400)

#: Headers of a subscription that cannot pay for extra usage (as observed on 2026-12-22).
SAFE_HEADERS = {
    "anthropic-ratelimit-unified-status": "allowed",
    "anthropic-ratelimit-unified-reset": _RESET_5H,
    "anthropic-ratelimit-unified-representative-claim": "five_hour",
    "anthropic-ratelimit-unified-overage-status": "rejected",
    "anthropic-ratelimit-unified-overage-disabled-reason": "member_zero_credit_limit",
    "anthropic-ratelimit-unified-overage-in-use": "false",
    "anthropic-ratelimit-unified-5h-utilization": "0.05",
    "anthropic-ratelimit-unified-5h-reset": _RESET_5H,
    "anthropic-ratelimit-unified-7d-utilization": "0.40",
    "anthropic-ratelimit-unified-7d-reset": _RESET_7D,
}
#: Paid extra usage would be possible: the harness must stop at once.
OVERAGE_ALLOWED = {**SAFE_HEADERS, "anthropic-ratelimit-unified-overage-status": "allowed"}


def tool_loop(_: int, __: dict[str, Any]) -> tuple[list[Block], str]:
    """Calls a tool that does not exist, forever: the CLI keeps asking the model."""
    block = {"type": "tool_use", "id": f"toolu_{time.monotonic_ns()}", "name": "Nope", "input": {}}
    return [block], "tool_use"


def say(text: str) -> Script:
    def script(_: int, __: dict[str, Any]) -> tuple[list[Block], str]:
        return [{"type": "text", "text": text}], "end_turn"

    return script


@dataclass
class FakeApi:
    script: Script = tool_loop
    headers: dict[str, str] = field(default_factory=lambda: dict(SAFE_HEADERS))
    requests: list[tuple[float, str]] = field(default_factory=list)  # (monotonic time, path)
    port: int = 0
    delay: float = 0.0  # seconds before each model response
    answer_model: str | None = None  # answer as this model instead of the requested one
    bodies: list[str] = field(default_factory=list)  # raw request bodies (what the model sees)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def model_requests(self, after: float = 0.0) -> int:
        return sum(1 for t, path in self.requests if path.startswith("/v1/messages") and t > after)


def _sse(blocks: list[Block], stop: str, model: str) -> Iterator[str]:
    def event(kind: str, data: dict[str, Any]) -> str:
        return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"

    message: dict[str, Any] = {
        "id": f"msg_{time.monotonic_ns()}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 1},
    }
    yield event("message_start", {"message": message})
    for i, block in enumerate(blocks):
        if block["type"] == "text":
            yield event(
                "content_block_start", {"index": i, "content_block": {"type": "text", "text": ""}}
            )
            delta = {"type": "text_delta", "text": block["text"]}
        else:
            start = {**block, "input": {}}
            yield event("content_block_start", {"index": i, "content_block": start})
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        yield event("content_block_delta", {"index": i, "delta": delta})
        yield event("content_block_stop", {"index": i})
    stop_delta = {
        "delta": {"stop_reason": stop, "stop_sequence": None},
        "usage": {"output_tokens": 5},
    }
    yield event("message_delta", stop_delta)
    yield event("message_stop", {})


def _handler(api: FakeApi) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_: Any) -> None:  # keep test output clean
            return

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            api.requests.append((time.monotonic(), self.path))
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802 - http.server API
            api.requests.append((time.monotonic(), self.path))
            length = int(self.headers.get("content-length") or 0)
            raw = self.rfile.read(length) or b"{}"
            api.bodies.append(raw.decode("utf-8", "replace"))
            body = json.loads(raw)
            if not self.path.startswith("/v1/messages") or "count_tokens" in self.path:
                self.send_response(404)
                self.end_headers()
                return
            time.sleep(api.delay)
            blocks, stop = api.script(api.model_requests(), body)
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            for name, value in api.headers.items():
                self.send_header(name, value)
            self.end_headers()
            model = api.answer_model or str(body.get("model", "claude-opus-5-6"))
            for chunk in _sse(blocks, stop, model):
                self.wfile.write(chunk.encode("utf-8"))
                self.wfile.flush()

    return Handler


@contextmanager
def running(api: FakeApi) -> Iterator[FakeApi]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(api))
    api.port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield api
    finally:
        server.shutdown()
        server.server_close()
