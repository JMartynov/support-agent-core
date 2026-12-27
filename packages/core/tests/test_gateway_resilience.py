"""T-13 TC-13-06 … TC-13-13: concurrency cap, token bucket, daily quota, circuit breakers,
LoopCutoff and the ``RateLimiter`` port.

Every window, cooldown and wait runs on an injected clock with an instant ``sleep``
(NFR-13-01); no network, no real LLM, synthetic data only.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import AUTH, KNOWLEDGE, REF, TENANT, Harness, as_json, rule_based, scripted
from core_testkit import ticket as make_ticket
from saf_adapter_sdk import (
    DailyQuotaExceededError,
    RateLimitProfile,
    TransientNetworkError,
    WriteTimeoutUnknownOutcome,
)
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core.gateway.circuit_breaker import (
    CircuitBreaker,
    CircuitBreakerConfig,
    CircuitOpenError,
    CircuitState,
)
from saf_core.gateway.egress import (
    EGRESS_POLICY,
    EgressCircuitOpenError,
    EgressGuard,
    EgressGuards,
    egress_adapter_breakers,
)
from saf_core.gateway.gateway import (
    Budget,
    BudgetExceededError,
    GatewayError,
    SessionScope,
    ToolGateway,
)
from saf_core.gateway.rate_limiter import (
    ConcurrencyGuard,
    InProcessTokenBucketLimiter,
    LimiterTime,
    RateLimiter,
    RateLimitWaitTimeoutError,
)
from saf_core.knowledge.engine import KnowledgeEngine
from saf_core.llm_router.router import (
    FakeLLMClient,
    LLMCircuitOpenError,
    LLMError,
    LLMRequest,
    create_llm_client,
    llm_provider_breakers,
    with_breaker,
)
from saf_storage_sqlite import init_db

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
TICKET = make_ticket("t_gw", "Cannot connect to the cluster", SRV)


@dataclass
class FakeTime:
    """Monotonic seconds, a UTC wall clock that moves with it, and an instant ``sleep``."""

    now: float = 0.0
    sleeps: list[float] = field(default_factory=list)

    def clock(self) -> float:
        return self.now

    def wall(self) -> datetime:
        return REF + timedelta(seconds=self.now)

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(round(seconds, 6))
        self.now += seconds

    def timing(self) -> LimiterTime:
        return LimiterTime(clock=self.clock, sleep=self.sleep, wall_clock=self.wall)


def profile(rpw: int = 1000, window: int = 1, concurrent: int = 100, **kw: Any) -> RateLimitProfile:
    return RateLimitProfile(
        requests_per_window=rpw, window_sec=window, max_concurrent_requests=concurrent, **kw
    )


def gateway(adapter: FakeAdapter, tmp_path: Path, egress: EgressGuard | None) -> ToolGateway:
    knowledge = KnowledgeEngine(init_db(tmp_path / "gw.db", fs_type_detector=lambda _p: "ext4"))
    budget = Budget(max_reads=50)
    scope = SessionScope(AUTH, "t_gw", REF, budget, egress=egress)
    return ToolGateway(adapter, knowledge, scope)


def run(coro: Awaitable[Any]) -> Any:
    async def _main() -> Any:
        return await coro

    return asyncio.run(_main())


# ------------------------------------------------------------------ TC-13-06 concurrency
def test_tc_13_06_concurrency_cap_holds_15_parallel_calls_to_3() -> None:
    guards = EgressGuards(profile(concurrent=3))
    guard = guards.for_key(TENANT)
    active, peak = 0, 0

    async def call() -> None:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        for _ in range(3):
            await asyncio.sleep(0)  # yield: let the other tasks try to enter
        active -= 1

    async def burst(n: int) -> None:
        await asyncio.gather(*(guard.call(call) for _ in range(n)))

    run(burst(15))
    assert peak == 3  # strictly the cap, and the cap is reached
    peak = 0
    run(burst(20))  # EC-13-05
    assert peak == 3


def test_tc_13_06_partner_guard_rejects_invalid_cap() -> None:
    with pytest.raises(ValueError):
        ConcurrencyGuard(0)


# ------------------------------------------------------------------ TC-13-07 token bucket
def test_tc_13_07_token_bucket_four_pass_four_wait() -> None:
    t = FakeTime()
    limiter = InProcessTokenBucketLimiter(profile(rpw=4, window=1), t.timing())
    admitted: list[float] = []

    async def eight() -> None:
        async def one() -> None:
            await limiter.acquire(TENANT)
            admitted.append(round(t.now, 6))

        await asyncio.gather(*(one() for _ in range(8)))

    run(eight())
    assert admitted[:4] == [0.0, 0.0, 0.0, 0.0]  # the first 4 pass immediately
    assert admitted[4:] == [0.25, 0.5, 0.75, 1.0]  # the rest are held back (backpressure)
    assert t.sleeps == [0.25, 0.25, 0.25, 0.25]


def test_tc_13_07_partner_wait_longer_than_max_wait_fails_closed() -> None:
    t = FakeTime()
    limiter = InProcessTokenBucketLimiter(profile(rpw=1, window=10), t.timing(), max_wait_sec=5)
    run(limiter.acquire(TENANT))
    with pytest.raises(RateLimitWaitTimeoutError):
        run(limiter.acquire(TENANT))
    assert t.sleeps == []  # it did not wait 10 s to then fail
    run(limiter.acquire("tenant_other"))  # buckets are per key


# ------------------------------------------------------------------ TC-13-08 daily quota
def test_tc_13_08_daily_quota_sixth_call_is_refused(tmp_path: Path) -> None:
    t = FakeTime()
    limiter = InProcessTokenBucketLimiter(profile(daily_quota=5), t.timing())
    for _ in range(5):
        run(limiter.acquire(TENANT))
    with pytest.raises(DailyQuotaExceededError) as caught:
        run(limiter.acquire(TENANT))
    assert caught.value.retry_after_sec > 0
    t.now += 24 * 3600  # next UTC day: the quota is fresh again
    run(limiter.acquire(TENANT))


def test_tc_13_08_partner_quota_refusal_sends_nothing(tmp_path: Path) -> None:
    """EC-13-06: the 11th request of ``daily_quota=10`` never reaches the adapter."""
    t = FakeTime()
    adapter = FakeAdapter(tickets=[TICKET])
    guards = EgressGuards(profile(daily_quota=10), timing=t.timing())
    guard = guards.for_key(TENANT)
    calls = 0

    async def read() -> None:
        nonlocal calls
        calls += 1
        await adapter.get_ticket_version("t_gw")

    for _ in range(10):
        run(guard.call(read))
    with pytest.raises(DailyQuotaExceededError):
        run(guard.call(read))
    assert calls == 10
    assert state_of(guard.breaker) == CircuitState.CLOSED  # a local refusal is no helpdesk failure


# ------------------------------------------------------------------ TC-13-09 / 10 breaker
class Flaky:
    """An adapter call that fails while ``errors`` holds exceptions, else succeeds."""

    def __init__(self, errors: list[BaseException]) -> None:
        self.errors = errors
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


def state_of(cb: CircuitBreaker) -> CircuitState:
    return cb.state  # a call, so mypy does not narrow the state across awaits


def breaker(t: FakeTime) -> CircuitBreaker:
    return CircuitBreaker("egress_adapter_cb:test", EGRESS_POLICY, clock=t.clock)


def _fail(cb: CircuitBreaker, op: Flaky, n: int) -> None:
    for _ in range(n):
        with pytest.raises(TransientNetworkError):
            run(cb.call(op))


def test_tc_13_09_adapter_breaker_full_cycle() -> None:
    t = FakeTime()
    cb = breaker(t)
    op = Flaky([TransientNetworkError("503") for _ in range(5)])
    _fail(cb, op, 4)
    assert state_of(cb) == CircuitState.CLOSED
    _fail(cb, op, 1)
    assert state_of(cb) == CircuitState.OPEN  # 5 failures in the 60 s window
    with pytest.raises(EgressCircuitOpenError) as caught:
        run(cb.call(op))
    assert op.calls == 5  # fail-fast: the helpdesk was not called
    assert isinstance(caught.value, GatewayError) and caught.value.code == "EGRESS_CIRCUIT_OPEN"
    t.now += 29.9
    assert state_of(cb) == CircuitState.OPEN
    t.now += 0.1  # cooldown_sec=30
    assert state_of(cb) == CircuitState.HALF_OPEN
    assert run(cb.call(op)) == "ok"
    assert state_of(cb) == CircuitState.HALF_OPEN
    assert run(cb.call(op)) == "ok"  # half_open_probe_limit=2 successful probes
    assert state_of(cb) == CircuitState.CLOSED


def test_tc_13_09_partner_old_failures_leave_the_window() -> None:
    t = FakeTime()
    cb = breaker(t)
    op = Flaky([TransientNetworkError("503") for _ in range(8)])
    _fail(cb, op, 4)
    t.now += 61  # the 4 failures are older than window_sec
    _fail(cb, op, 4)
    assert state_of(cb) == CircuitState.CLOSED
    stale = Flaky([ValueError("not a helpdesk failure") for _ in range(6)])
    for _ in range(6):
        with pytest.raises(ValueError):
            run(cb.call(stale))
    assert state_of(cb) == CircuitState.CLOSED


def _open_then_half_open(t: FakeTime, cb: CircuitBreaker) -> None:
    _fail(cb, Flaky([TransientNetworkError("503") for _ in range(5)]), 5)
    t.now += 30
    assert state_of(cb) == CircuitState.HALF_OPEN


def test_tc_13_10_failing_second_probe_reopens() -> None:
    t = FakeTime()
    cb = breaker(t)
    _open_then_half_open(t, cb)
    op = Flaky([])
    assert run(cb.call(op)) == "ok"  # probe 1 succeeds
    timeout = Flaky([WriteTimeoutUnknownOutcome("saf-cid")])
    with pytest.raises(WriteTimeoutUnknownOutcome):  # re-raised unchanged (ADR-005)
        run(cb.call(timeout))
    assert state_of(cb) == CircuitState.OPEN  # immediately back to OPEN
    t.now += 29
    with pytest.raises(CircuitOpenError):
        run(cb.call(op))  # a new cooldown started at the failed probe
    t.now += 1
    assert state_of(cb) == CircuitState.HALF_OPEN


def test_tc_13_10_partner_no_more_than_two_probes_at_once() -> None:
    t = FakeTime()
    cb = breaker(t)
    _open_then_half_open(t, cb)
    gate = asyncio.Event()
    started = 0

    async def slow() -> str:
        nonlocal started
        started += 1
        await gate.wait()
        return "ok"

    async def three() -> list[Any]:
        tasks = [asyncio.create_task(cb.call(slow)) for _ in range(3)]
        await asyncio.sleep(0)
        gate.set()
        return await asyncio.gather(*tasks, return_exceptions=True)

    results = run(three())
    assert started == 2 and sum(isinstance(r, CircuitOpenError) for r in results) == 1
    assert state_of(cb) == CircuitState.CLOSED


def test_tc_13_10_partner_config_is_validated() -> None:
    with pytest.raises(ValueError):
        CircuitBreakerConfig(failure_threshold=0)
    with pytest.raises(ValueError):
        CircuitBreakerConfig(cooldown_sec=0)


# ------------------------------------------------------------------ TC-13-11 independence
def _failing_llm(model_id: str) -> FakeLLMClient:
    def respond(_request: LLMRequest) -> str:
        raise LLMError("LLM endpoint returned HTTP 503", transient=True)

    return FakeLLMClient(respond, model_id=model_id)


REQUEST = LLMRequest(purpose="triage", system_blocks=("s",), user_content="u")


def test_tc_13_11_llm_breaker_open_leaves_adapter_and_fallback_closed(tmp_path: Path) -> None:
    t = FakeTime()
    llm_cbs = llm_provider_breakers(clock=t.clock)
    egress_cbs = egress_adapter_breakers(clock=t.clock)
    primary = with_breaker(_failing_llm("model-a"), "openai", llm_cbs)
    fallback = with_breaker(FakeLLMClient(["{}"], model_id="model-b"), "anthropic", llm_cbs)
    for _ in range(5):
        with pytest.raises(LLMError):
            run(primary.complete(REQUEST))
    assert primary.breaker.state == CircuitState.OPEN
    with pytest.raises(LLMCircuitOpenError) as caught:
        run(primary.complete(REQUEST))
    assert isinstance(caught.value, LLMError)  # the runner's existing LLM error handling applies
    # the fallback provider answers and its breaker stays CLOSED
    assert run(fallback.complete(REQUEST)).text == "{}"
    assert fallback.breaker.state == CircuitState.CLOSED
    # reading the ticket through the adapter breaker still works (EC-13-04)
    guards = EgressGuards(profile(), breakers=egress_cbs, timing=t.timing())
    gw = gateway(FakeAdapter(tickets=[TICKET]), tmp_path, guards.for_key(TENANT))
    bundle = run(gw.read("get_ticket_bundle"))
    assert bundle.ticket_id == "t_gw"
    assert egress_cbs.get(TENANT).state == CircuitState.CLOSED


def test_tc_13_11_partner_adapter_breaker_open_does_not_touch_llm(tmp_path: Path) -> None:
    t = FakeTime()
    llm_cbs = llm_provider_breakers(clock=t.clock)
    egress_cbs = egress_adapter_breakers(clock=t.clock)
    adapter = FakeAdapter(tickets=[TICKET], fault_injection=["transient"] * 5)
    guards = EgressGuards(profile(), breakers=egress_cbs, timing=t.timing())
    gw = gateway(adapter, tmp_path, guards.for_key(TENANT))
    for _ in range(5):
        with pytest.raises(TransientNetworkError):
            run(gw.read("get_ticket_bundle"))
    with pytest.raises(EgressCircuitOpenError):
        run(gw.read("get_ticket_bundle"))
    llm = with_breaker(FakeLLMClient(["{}"], model_id="model-a"), "openai", llm_cbs)
    assert run(llm.complete(REQUEST)).text == "{}"
    assert llm.breaker.state == CircuitState.CLOSED


def test_tc_13_11_partner_configured_client_is_guarded() -> None:
    client = create_llm_client({"provider": "ollama", "model": "m"}, llm_provider_breakers())
    assert client.model_id == "m" and hasattr(client, "breaker")


# ------------------------------------------------------------------ TC-13-12 loop cutoff
def test_tc_13_12_identical_reads_warn_then_budget_cuts(tmp_path: Path) -> None:
    gw = gateway(FakeAdapter(tickets=[TICKET]), tmp_path, None)
    gw.budget = Budget()  # max_tool_calls (max_reads) = 8, max_repeated_identical = 3
    warnings = []
    for _ in range(8):
        run(gw.read("list_audit_events"))
        warnings.append(gw.loop_warning)
    assert warnings == [False, False, True, True, True, True, True, True]
    assert gw.adapter_reads == 1  # repeats are served from the session read cache
    with pytest.raises(BudgetExceededError):
        run(gw.read("list_audit_events"))  # hard cutoff by code, whatever the model does
    gw.budget = Budget(max_reads=50)
    run(gw.read("list_templates"))
    assert gw.loop_warning is False  # a different call resets the streak


def test_tc_13_12_model_loop_in_investigate_is_cut_and_escalated(tmp_path: Path) -> None:
    call = {"tool": "search_verified_knowledge", "args": {"query": "querySrv"}}
    llm = scripted({"investigate": [as_json({"tool_calls": [call] * 12})]})
    h = Harness(tmp_path, [TICKET], llm=llm)
    out = h.run("t_gw")
    assert out.error_code == "TOOL_BUDGET_EXCEEDED"
    assert "loop_warning" in out.flags
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"
    hinted = [r for r in llm.requests if "loop_warning:" in r.user_content]
    assert hinted == []  # the budget ended the loop before another model round
    assert h.adapter.post_calls == 1  # the escalation note for the human


def test_tc_13_12_partner_wall_clock_cutoff(tmp_path: Path) -> None:
    t = FakeTime()
    knowledge = KnowledgeEngine(init_db(tmp_path / "gw.db", fs_type_detector=lambda _p: "ext4"))
    scope = SessionScope(AUTH, "t_gw", REF, Budget(), t.clock)
    gw = ToolGateway(FakeAdapter(tickets=[TICKET]), knowledge, scope)
    run(gw.read("get_ticket_bundle"))
    t.now += 60.1
    with pytest.raises(BudgetExceededError):
        run(gw.read("list_templates"))


# ------------------------------------------------------------------ TC-13-13 RateLimiter port
@dataclass
class RecordingLimiter:
    """A stand-in for a distributed (e.g. Redis) limiter."""

    keys: list[str] = field(default_factory=list)
    refuse: bool = False

    async def acquire(self, key: str) -> None:
        self.keys.append(key)
        if self.refuse:
            raise DailyQuotaExceededError(retry_after_sec=60)


class CountingAdapter(FakeAdapter):
    reads = 0

    async def list_audit_events(self, ticket_id: str, since: Any = None) -> Any:
        self.reads += 1
        return await super().list_audit_events(ticket_id, since)


def test_tc_13_13_substitute_rate_limiter_in_gateway(tmp_path: Path) -> None:
    limiter = RecordingLimiter()
    assert isinstance(limiter, RateLimiter)
    cb = CircuitBreaker("egress_adapter_cb:test", EGRESS_POLICY)
    egress = EgressGuard("tenant_x", limiter, ConcurrencyGuard(2), cb)
    adapter = CountingAdapter(tickets=[TICKET])
    gw = gateway(adapter, tmp_path, egress)
    run(gw.read("list_audit_events"))
    run(gw.read("get_ticket_bundle"))
    assert limiter.keys == ["tenant_x", "tenant_x"]
    limiter.refuse = True
    with pytest.raises(DailyQuotaExceededError):
        run(gw.read("list_templates"))
    assert adapter.reads == 1  # refused before the adapter was called


def test_tc_13_13_runner_uses_the_injected_limiter(tmp_path: Path) -> None:
    h = Harness(tmp_path, [TICKET], llm=rule_based())
    h.runner.rate_limiter = limiter = RecordingLimiter()
    h.runner._egress = None  # noqa: SLF001 - rebuild the guards with the injected limiter
    out = h.run("t_gw")
    assert out.outcome == "SUCCEEDED"
    assert limiter.keys and set(limiter.keys) == {TENANT}


def test_tc_13_13_partner_runner_quota_refusal_writes_nothing(tmp_path: Path) -> None:
    h = Harness(tmp_path, [TICKET], llm=rule_based(), knowledge=list(KNOWLEDGE))
    h.runner.rate_limiter = RecordingLimiter(refuse=True)
    h.runner._egress = None  # noqa: SLF001
    out = h.run("t_gw")
    assert out.outcome == "FAILED" and out.error_code == "DailyQuotaExceededError"
    assert h.adapter.post_calls == 0
    record = h.rows("SELECT decision_json FROM audit_trail_decisions ORDER BY seq DESC LIMIT 1")
    assert json.loads(record[0]["decision_json"])["outcome"] == "FAILED"
