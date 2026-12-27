"""H-01: the MCP tools on the shared T-13 egress guards (H01-TC-13 … H01-TC-16) and the
architecture check (H01-TC-18). No network: FakeAdapter, injected clocks."""

from __future__ import annotations

import ast
import asyncio
import contextlib
import contextvars
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp_testkit import CLEAN, TENANT, Harness, call_tool, run_sync, text_of
from saf_adapter_sdk import AdapterCapabilities, AuthError, RateLimitProfile, TransientNetworkError
from saf_core.gateway.egress import egress_adapter_breakers
from saf_core.gateway.rate_limiter import RateLimitWaitTimeoutError
from saf_mcp_server import tools_write
from saf_mcp_server.tools_write import WriteCall

SRC = Path(__file__).resolve().parents[1] / "src" / "saf_mcp_server"
PROPOSE = "write_note:draft"
GOOD_PROPOSAL = {
    "triage": {"topic": "connectivity_dns", "summary": "SRV lookup fails."},
    "draft": {
        "text": "Please check the DNS SRV record, see kb_dns_srv_01.",
        "cited_kb_ids": ["kb_dns_srv_01"],
    },
}
NETWORK = (
    "get_ticket_bundle",
    "list_audit_events",
    "list_templates",
    "list_knowledge",
    "get_ticket_version",
    "find_note_by_correlation_id",
    "add_internal_note",
    "get_customer_context",
    "list_directory_and_acl",
)


@dataclass
class RecordingLimiter:
    keys: list[str] = field(default_factory=list)

    async def acquire(self, key: str) -> None:
        self.keys.append(key)


@dataclass
class Counter:
    """Counts the outermost adapter calls (FakeAdapter calls its own lookup inside a POST)."""

    calls: list[str] = field(default_factory=list)
    #: Nesting depth per task: an adapter method calling another one counts once, while
    #: parallel calls (one task each) all count.
    depth: contextvars.ContextVar[int] = field(
        default_factory=lambda: contextvars.ContextVar("depth", default=0)
    )
    active: int = 0
    peak: int = 0

    def wrap(self, name: str, real: Callable[..., Awaitable[Any]], delay: float = 0.0) -> Any:
        async def counted(*args: Any, **kwargs: Any) -> Any:
            if self.depth.get() == 0:
                self.calls.append(name)
            token = self.depth.set(self.depth.get() + 1)
            self.active += 1
            self.peak = max(self.peak, self.active)
            try:
                if delay:
                    await asyncio.sleep(delay)
                return await real(*args, **kwargs)
            finally:
                self.active -= 1
                self.depth.reset(token)

        return counted


def _count(h: Harness, delay: float = 0.0, names: tuple[str, ...] = NETWORK) -> Counter:
    counter = Counter()
    for name in names:
        setattr(h.adapter, name, counter.wrap(name, getattr(h.adapter, name), delay))
    return counter


def _profile(h: Harness, profile: RateLimitProfile) -> None:
    real = h.adapter.get_capabilities

    async def caps() -> AdapterCapabilities:
        return (await real()).model_copy(update={"rate_limit_profile": profile})

    h.adapter.get_capabilities = caps  # type: ignore[method-assign]


def _ready(h: Harness) -> str:
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t_clean"})
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"})
    return str(bundle["correlation_id"])


# ------------------------------------------------------------------ H01-TC-13


def test_h01_tc_13_every_adapter_call_passes_the_shared_guard(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    limiter = RecordingLimiter()
    h.backend.rate_limiter = limiter
    counter = _count(h)
    cid = _ready(h)
    guards = h.backend._egress
    args = {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid}
    assert h.ok(PROPOSE, args)["status"] == "WRITTEN"
    assert h.backend._egress is guards is not None  # one guard set for every tool call
    assert {"list_knowledge", "get_ticket_version", "add_internal_note"} <= set(counter.calls)
    assert "find_note_by_correlation_id" in counter.calls
    assert len(limiter.keys) == len(counter.calls) and set(limiter.keys) == {TENANT}


# ------------------------------------------------------------------ H01-TC-14


def test_h01_tc_14_parallel_tool_calls_respect_the_concurrency_cap(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    _profile(h, RateLimitProfile(requests_per_window=1000, window_sec=1, max_concurrent_requests=2))
    counter = _count(h, delay=0.02, names=("get_ticket_bundle", "list_audit_events"))

    async def burst() -> list[Any]:
        calls = [
            call_tool(h.server, "read_ticket", {"ticket_id": "t_clean", "parts": ["history"]})
            for _ in range(6)
        ]
        return list(await asyncio.gather(*calls))

    results = run_sync(burst())
    assert not [r for r in results if r.is_error]
    assert len(counter.calls) >= 6 and counter.peak == 2


# ------------------------------------------------------------------ H01-TC-15


@dataclass
class Tick:
    now: float = 1000.0

    def __call__(self) -> float:
        return self.now


def test_h01_tc_15_adapter_breaker_fails_fast_and_recovers(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    tick = Tick()
    h.backend.egress_breakers = egress_adapter_breakers(clock=tick)
    real = h.adapter.get_ticket_bundle
    failures = [TransientNetworkError("FAKE 503")] * 5

    async def flaky(ticket_id: str) -> Any:
        if failures:
            raise failures.pop()
        return await real(ticket_id)

    h.adapter.get_ticket_bundle = flaky  # type: ignore[method-assign]
    counter = _count(h, names=("get_ticket_bundle",))
    bundle = {"ticket_id": "t_clean"}
    for _ in range(5):
        assert h.call("read_ticket:messages", bundle).is_error
    assert len(counter.calls) == 5
    refused = h.call("read_ticket:messages", bundle)
    assert refused.is_error and "EGRESS_CIRCUIT_OPEN" in text_of(refused)
    assert len(counter.calls) == 5  # fail fast: the helpdesk was not called
    tick.now += 31  # cooldown_sec = 30: half-open probes close the circuit again
    assert not h.call("read_ticket:messages", bundle).is_error
    assert not h.call("read_ticket:messages", bundle).is_error


def test_h01_tc_15_open_circuit_refuses_the_write_before_sending(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    h.backend.egress_breakers = egress_adapter_breakers(clock=Tick())
    cid = _ready(h)
    run, early = run_sync(tools_write.open_for_write(WriteCall(h.backend, PROPOSE, "t_clean", cid)))
    assert early is None

    async def down() -> None:
        raise TransientNetworkError("FAKE 503")

    async def trip() -> None:
        guard = await h.backend.egress()
        for _ in range(5):
            with contextlib.suppress(TransientNetworkError):
                await guard.call(down)

    run_sync(trip())
    written = run_sync(tools_write.write_note(run, "body", None))
    assert written.status == "FAILED" and written.error == "EGRESS_CIRCUIT_OPEN"
    assert h.adapter.post_calls == 0
    assert h.rows("SELECT status FROM execution_ledger WHERE status = 'PENDING'") == []


# ------------------------------------------------------------------ H01-TC-16


def test_h01_tc_16_rate_limit_refusal_is_reported_as_rate_limited(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])

    @dataclass
    class Refusing:
        async def acquire(self, key: str) -> None:
            raise RateLimitWaitTimeoutError(retry_after_sec=30, message="FAKE wait timeout")

    h.backend.rate_limiter = Refusing()
    result = h.call("read_ticket:messages", {"ticket_id": "t_clean"})
    assert result.is_error and "RATE_LIMITED: RateLimitWaitTimeoutError" in text_of(result)


def test_h01_tc_16_changed_version_is_stale_before_the_step_is_leased(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _ready(h)

    async def moved(ticket_id: str) -> str:
        return "99"  # a human changed the ticket after the read

    h.adapter.get_ticket_version = moved  # type: ignore[method-assign]
    args = {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid}
    out = h.ok(PROPOSE, args)
    assert out["status"] == "STALE_CONTEXT" and h.adapter.post_calls == 0
    assert h.rows("SELECT status FROM execution_ledger") == []


def test_a_refused_key_is_named_at_the_first_question_for_the_capabilities(tmp_path: Path) -> None:
    """Issue #262: it was an INTERNAL_ERROR that asked for a hand-over nobody could write."""
    h = Harness(tmp_path, [CLEAN])

    async def refused() -> AdapterCapabilities:
        raise AuthError("private detail")

    h.adapter.get_capabilities = refused  # type: ignore[method-assign]
    error = text_of(h.call("read_ticket:messages", {"ticket_id": "t_clean"}))
    assert "ADAPTER_ERROR: AuthError" in error
    assert "INTERNAL_ERROR" not in error and "private detail" not in error


# ------------------------------------------------------------------ H01-TC-18


def _names(path: Path) -> tuple[set[str], set[str]]:
    """(every attribute / name referenced, every attribute that is called directly)."""
    referenced: set[str] = set()
    called: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Attribute):
            referenced.add(node.attr)
        elif isinstance(node, ast.Name):
            referenced.add(node.id)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            called.add(node.func.attr)
    return referenced, called


def test_h01_tc_18_no_private_ledger_or_kill_switch_glue_and_no_unguarded_calls() -> None:
    referenced: set[str] = set()
    called: set[str] = set()
    for path in sorted(SRC.rglob("*.py")):
        ref, call = _names(path)
        referenced |= ref
        called |= call
    assert not referenced & {"KillSwitchWatcher", "Ledger", "reconcile_only"}
    assert not called & {"ledger_pending", "ledger_status"}  # the old private ledger glue
    direct = {"add_internal_note", "find_note_by_correlation_id", "list_knowledge"}
    assert not called & direct, sorted(called & direct)  # only through the egress guard
