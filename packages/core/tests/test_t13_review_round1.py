"""T-13 review round 1: regression tests (they fail on 538c106).

R1-1 only real parse/normalise errors are dead-lettered; R1-2 capability/DLQ checks run inside the
audited run; R1-3 only transient LLM errors open the breaker; R1-4 a failing human queue cannot
keep a run open; R1-5 concurrent first runs share one set of egress guards; plus the per-loop
primitive guard.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from core_testkit import AUTH, KNOWLEDGE, REF, Harness, make_db, rule_based, run_sync, settings
from core_testkit import ticket as make_ticket
from saf_adapter_sdk import (
    AdapterCapabilities,
    CanonicalTicketBundle,
    TransientNetworkError,
)
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core import AgentRunner, TicketEvent
from saf_core.gateway.circuit_breaker import CircuitState
from saf_core.gateway.rate_limiter import ConcurrencyGuard
from saf_core.llm_router.contracts import PaidCalls
from saf_core.llm_router.router import (
    Endpoint,
    LLMError,
    LLMRequest,
    OpenAICompatibleClient,
    llm_provider_breakers,
    with_breaker,
)
from saf_core.reliability import HumanReviewRequest
from saf_storage_sqlite import Database

PAID: PaidCalls = "allowed_without_limit"
SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
TICKET = make_ticket("t_r1", "Cannot connect to the cluster", SRV)


def _runs(db: Database) -> list[tuple[str, str | None]]:
    conn = db.connect()
    try:
        rows = conn.execute("SELECT fsm_state, error_code FROM workflow_runs ORDER BY rowid")
        return [(str(r[0]), r[1]) for r in rows.fetchall()]
    finally:
        conn.close()


def _decisions(db: Database) -> list[str]:
    conn = db.connect()
    try:
        rows = conn.execute("SELECT decision_type FROM audit_trail_decisions ORDER BY seq")
        return [str(r[0]) for r in rows.fetchall()]
    finally:
        conn.close()


class BrokenAdapter(FakeAdapter):
    """``get_ticket_bundle`` raises ``error`` (set per test)."""

    error: BaseException | None = None

    async def get_ticket_bundle(self, ticket_id: str) -> CanonicalTicketBundle:
        if self.error is not None:
            raise self.error
        return await super().get_ticket_bundle(ticket_id)


def _runner(tmp_path: Path, adapter: FakeAdapter) -> AgentRunner:
    runner = AgentRunner(adapter, make_db(tmp_path), settings(), rule_based())
    run_sync(runner.sync_knowledge(AUTH))
    return runner


def _event(event_id: str = "ev1") -> TicketEvent:
    return TicketEvent(event_id=event_id, ticket_id="t_r1")


# ------------------------------------------------------------------ R1-1
def test_r1_1_adapter_timeout_is_never_dead_lettered(tmp_path: Path) -> None:
    adapter = BrokenAdapter(tickets=[TICKET], knowledge=KNOWLEDGE)
    adapter.error = TimeoutError()
    runner = _runner(tmp_path, adapter)
    for _ in range(3):
        with pytest.raises(TimeoutError):  # T-06: unexpected -> INTERNAL_ERROR, re-raised
            run_sync(runner.run(_event(), AUTH, REF))
    assert _runs(runner.store._db) == [("DONE", "INTERNAL_ERROR")] * 3  # noqa: SLF001
    adapter.error = None
    assert run_sync(runner.run(_event(), AUTH, REF)).outcome == "SUCCEEDED"


def test_r1_1_sqlite_error_in_ingest_is_internal_error(tmp_path: Path) -> None:
    adapter = BrokenAdapter(tickets=[TICKET], knowledge=KNOWLEDGE)
    adapter.error = sqlite3.OperationalError("database is locked")
    runner = _runner(tmp_path, adapter)
    for _ in range(3):
        with pytest.raises(sqlite3.OperationalError):
            run_sync(runner.run(_event(), AUTH, REF))
    assert ("DEAD_LETTER", "TICKET_PARSE_ERROR") not in _runs(runner.store._db)  # noqa: SLF001
    assert {e for _, e in _runs(runner.store._db)} == {"INTERNAL_ERROR"}  # noqa: SLF001


def test_r1_1_bug_outside_the_bundle_parse_is_not_a_parse_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ValueError raised by our own code in INGEST (here: the echo filter) is a defect."""
    runner = _runner(tmp_path, FakeAdapter(tickets=[TICKET], knowledge=KNOWLEDGE))

    def broken(*_args: Any) -> bool:
        raise ValueError("bug in the echo filter")

    monkeypatch.setattr("saf_core.fsm.runner.is_echo", broken)
    with pytest.raises(ValueError):
        run_sync(runner.run(_event(), AUTH, REF))
    assert _runs(runner.store._db) == [("DONE", "INTERNAL_ERROR")]  # noqa: SLF001


def test_r1_1_partner_invalid_bundle_payload_is_still_a_parse_error(tmp_path: Path) -> None:
    adapter = BrokenAdapter(tickets=[TICKET], knowledge=KNOWLEDGE)
    adapter.error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "FAKE_ invalid start byte")
    runner = _runner(tmp_path, adapter)
    out = run_sync(runner.run(_event(), AUTH, REF))
    assert out.outcome == "FAILED" and out.error_code == "TICKET_PARSE_ERROR"


# ------------------------------------------------------------------ R1-2
class CapsAdapter(FakeAdapter):
    """``get_capabilities`` fails ``failures`` times, optionally yielding to the loop first."""

    failures = 0
    calls = 0
    yields = 0

    async def get_capabilities(self) -> AdapterCapabilities:
        self.calls += 1
        for _ in range(self.yields):
            await asyncio.sleep(0)
        if self.failures:
            self.failures -= 1
            raise TransientNetworkError("FAKE_ 503 on capabilities")
        return await super().get_capabilities()


def test_r1_2_capability_error_closes_an_audited_run(tmp_path: Path) -> None:
    adapter = CapsAdapter(tickets=[TICKET], knowledge=KNOWLEDGE)
    runner = AgentRunner(adapter, make_db(tmp_path), settings(), rule_based())
    adapter.failures = 1
    out = run_sync(runner.run(_event(), AUTH, REF))
    assert out.outcome == "FAILED" and out.error_code == "TransientNetworkError"
    assert _runs(runner.store._db) == [("DONE", "TransientNetworkError")]  # noqa: SLF001
    assert _decisions(runner.store._db) == ["FAILED"]  # noqa: SLF001
    assert run_sync(runner.run(_event("ev2"), AUTH, REF)).outcome == "SUCCEEDED"


# ------------------------------------------------------------------ R1-3
REQUEST = LLMRequest(purpose="triage", system_blocks=("s",), user_content="u")


def _http_client(
    status: int | None, monkeypatch: pytest.MonkeyPatch
) -> tuple[OpenAICompatibleClient, list[int]]:
    """An OpenAI-compatible client over ``httpx.MockTransport``; ``None`` = connection error."""
    monkeypatch.setenv("SAF_T13_FAKE_KEY", "FAKE_" + "k" * 12)
    sent: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(1)
        if status is None:
            raise httpx.ConnectError("FAKE_ refused", request=request)
        return httpx.Response(status, json={"error": "x"})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    endpoint = Endpoint("https://llm.example.test/v1", "model-a", "SAF_T13_FAKE_KEY", PAID)
    return OpenAICompatibleClient(endpoint, http), sent


@pytest.mark.parametrize("status", [400, 401, 404, 422])
def test_r1_3_client_errors_do_not_open_the_llm_breaker(
    status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, sent = _http_client(status, monkeypatch)
    guarded = with_breaker(client, "openai", llm_provider_breakers())
    for _ in range(6):
        with pytest.raises(LLMError):
            run_sync(guarded.complete(REQUEST))
    assert guarded.breaker.state == CircuitState.CLOSED and len(sent) == 6


@pytest.mark.parametrize("status", [429, 500, 503, None])
def test_r1_3_partner_transient_errors_open_the_llm_breaker(
    status: int | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, sent = _http_client(status, monkeypatch)
    guarded = with_breaker(client, "openai", llm_provider_breakers())
    for _ in range(6):
        with pytest.raises(LLMError):
            run_sync(guarded.complete(REQUEST))
    assert guarded.breaker.state == CircuitState.OPEN and len(sent) == 5  # 6th: fail-fast


def test_r1_3_invalid_response_body_does_not_open_the_breaker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = _http_client(200, monkeypatch)  # 200 with an unexpected shape
    guarded = with_breaker(client, "openai", llm_provider_breakers())
    for _ in range(6):
        with pytest.raises(LLMError):
            run_sync(guarded.complete(REQUEST))
    assert guarded.breaker.state == CircuitState.CLOSED


# ------------------------------------------------------------------ R1-4
class FailingQueue:
    async def queue_for_human_approval(self, request: HumanReviewRequest) -> None:
        raise RuntimeError("human queue unavailable")

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        return None


def test_r1_4_failing_human_queue_still_dead_letters_and_audits(tmp_path: Path) -> None:
    adapter = BrokenAdapter(tickets=[TICKET], knowledge=KNOWLEDGE)
    adapter.error = ValueError("FAKE_ undecodable bundle payload")
    runner = _runner(tmp_path, adapter)
    runner.human_queue = FailingQueue()
    outs = [run_sync(runner.run(_event(), AUTH, REF)) for _ in range(3)]  # never raises
    assert outs[-1].final_state == "DEAD_LETTER"
    assert "human_review_required" in outs[-1].flags
    assert _runs(runner.store._db)[-1] == ("DEAD_LETTER", "TICKET_PARSE_ERROR")  # noqa: SLF001
    assert len(_decisions(runner.store._db)) == 3  # noqa: SLF001
    skipped = run_sync(runner.run(_event(), AUTH, REF))
    assert skipped.error_code == "DEAD_LETTER"


# ------------------------------------------------------------------ R1-5
def test_r1_5_concurrent_first_runs_share_one_set_of_guards(tmp_path: Path) -> None:
    adapter = CapsAdapter(tickets=[TICKET], knowledge=KNOWLEDGE)
    adapter.yields = 3
    runner = AgentRunner(adapter, make_db(tmp_path), settings(), None)

    async def both() -> list[Any]:
        return list(await asyncio.gather(*(runner.egress_guard("tenant_a") for _ in range(4))))

    guards = run_sync(both())
    assert len({id(g.concurrency) for g in guards}) == 1
    assert len({id(g.limiter) for g in guards}) == 1
    assert len({id(g.breaker) for g in guards}) == 1


def test_r1_5_partner_concurrent_runs_respect_the_cap(tmp_path: Path) -> None:
    h = Harness(tmp_path, [TICKET], llm=rule_based())
    events = [TicketEvent(event_id=f"ev{n}", ticket_id="t_r1") for n in range(3)]

    async def all_runs() -> None:
        await asyncio.gather(*(h.runner.run(e, AUTH, REF) for e in events))

    run_sync(all_runs())
    assert h.runner._egress is not None  # noqa: SLF001
    assert h.adapter.post_calls == 1  # one note for the one message


# ------------------------------------------------------------------ per-loop primitives
def test_r1_minor_guard_refuses_a_second_running_loop() -> None:
    guard = ConcurrencyGuard(1)
    entered, release = threading.Event(), threading.Event()

    async def hold() -> None:
        async with guard.slot("k"):
            entered.set()
            while not release.is_set():
                await asyncio.sleep(0.001)

    thread = threading.Thread(target=lambda: asyncio.run(hold()))
    thread.start()
    try:
        assert entered.wait(5)

        async def other() -> None:
            async with guard.slot("k"):
                pass

        with pytest.raises(RuntimeError, match="event loop"):
            asyncio.run(other())
    finally:
        release.set()
        thread.join(5)

    async def later() -> None:  # the first loop has finished: a new loop may use the guard
        async with guard.slot("k"):
            pass

    asyncio.run(later())
