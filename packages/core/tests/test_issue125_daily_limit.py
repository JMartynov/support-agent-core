"""G-06 (issue #125): the worst case of a paid call is taken from the money of the day before it."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
from core_testkit import TENANT, Harness, run_sync
from core_testkit import ticket as make_ticket
from saf_core.llm_router.breakers import llm_provider_breakers
from saf_core.llm_router.contracts import (
    AIUnavailableError,
    DailyLimitNotCheckedError,
    DailyLimitReachedError,
    LLMClient,
    LLMRequest,
    PaidCallRefusedError,
)
from saf_core.llm_router.daily_limit import DailyLimit, worst_case_micros
from saf_core.llm_router.http import (
    AnthropicClient,
    Endpoint,
    GeminiClient,
    OpenAICompatibleClient,
)
from saf_core.llm_router.pricing import ModelPrice, PricingRegistry
from saf_core.llm_router.router import LLMError, LLMRouter, RouterOptions, create_llm_client
from saf_core.llm_router.upstreams import (
    ChatUpstream,
    FakeLLMUpstream,
    OpenAICompatibleUpstream,
    UpstreamSpec,
)
from saf_core.reliability.cli import main as saf_cli

KEY = "SAF_I125_FAKE_KEY"
REMOTE = "https://llm.example.test/v1"
NOON = datetime(2026, 6, 1, 12, tzinfo=UTC)
REQUEST = LLMRequest("draft", ("rules",), "question", max_tokens=100, tenant_id="t")
PRICE = {"input_per_1m": "1", "output_per_1m": "10", "cache_write_per_1m": "2"}
PROVIDERS = ("openai_compatible", "anthropic", "gemini")
PRICING = {
    "pricing_version": "test",
    "currency": "EUR",
    "models": {f"{provider}/m": PRICE for provider in PROVIDERS},
}
OK: dict[str, Any] = {
    "choices": [{"message": {"content": "hello"}}],
    "usage": {"prompt_tokens": 50, "completion_tokens": 5},
}
Reply = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(KEY, "FAKE_i125_api_key_0123456789")


def answer(body: dict[str, Any]) -> Reply:
    return lambda _request: httpx.Response(200, json=body)


GOOD = answer(OK)


class Setup:
    """A limit, a paid model behind it and a wire that counts the requests."""

    def __init__(self, tmp_path: Path, amount: str = "0.01", reply: Reply = GOOD) -> None:
        self.path = tmp_path / "money.db"
        block = {"amount": amount, "currency": "EUR", "database": str(self.path)}
        self.limit = DailyLimit.open(block, PricingRegistry.from_mapping(PRICING))
        self.limit.clock = lambda: NOON
        self.reply = reply
        self.sent = 0
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.sent += 1
        return self.reply(request)

    def upstream(self) -> ChatUpstream:
        limit = self.limit.for_model(("openai_compatible", "m"))
        spec = UpstreamSpec("m", REMOTE, KEY, paid_calls="allowed_with_daily_limit", limit=limit)
        return OpenAICompatibleUpstream(spec, self.http)

    def rows(self) -> list[tuple[int, int | None]]:
        return _db_rows(self.path)


async def _no_sleep(_seconds: float) -> None:
    return None


def router(*chain: ChatUpstream) -> LLMRouter:
    options = RouterOptions(breakers=llm_provider_breakers(), sleep=_no_sleep)
    return LLMRouter({"reasoning": chain}, options)


def test_the_worst_case_is_reserved_before_and_the_real_usage_counts_after(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    seen: list[tuple[int, int | None]] = []
    body = 0

    def reply(request: httpx.Request) -> httpx.Response:
        nonlocal body
        body = len(request.content)
        seen.extend(s.rows())
        return httpx.Response(200, json=OK)

    s.reply = reply
    run_sync(s.upstream().complete(REQUEST))
    [(reserved, open_then)] = seen
    assert open_then is None and reserved >= (body + 100) * 2 + 100 * 10
    assert s.rows() == [(reserved, 50 * 1 + 5 * 10)]


def test_without_money_nothing_is_sent(tmp_path: Path) -> None:
    s = Setup(tmp_path, amount="0.001")
    with pytest.raises(DailyLimitReachedError, match="2026-06-01") as caught:
        run_sync(router(s.upstream()).complete(REQUEST))
    assert caught.value.code == "DAILY_LIMIT_REACHED"
    assert s.sent == 0 and s.rows() == []


def _broken(_request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("slow")


@pytest.mark.parametrize(
    "reply",
    [
        _broken,
        lambda _r: httpx.Response(500),
        lambda _r: httpx.Response(200, text="no json"),
        answer({"usage": OK["usage"]}),
        answer({"choices": OK["choices"]}),
        *(
            answer({"choices": OK["choices"], "usage": usage})
            for usage in (
                {"prompt_tokens": 0, "completion_tokens": 0},
                {"prompt_tokens": 50},
                {"prompt_tokens": -50, "completion_tokens": 5},
                {"prompt_tokens": "50", "completion_tokens": 5},
                {"prompt_tokens": 5.5, "completion_tokens": 5},
                {**OK["usage"], "prompt_tokens_details": {"cached_tokens": 51}},
            )
        ),
    ],
)
def test_an_unknown_usage_keeps_the_full_reservation(tmp_path: Path, reply: Reply) -> None:
    s = Setup(tmp_path, reply=reply)
    with contextlib.suppress(LLMError):
        run_sync(s.upstream().complete(REQUEST))
    [(_, used)] = s.rows()
    assert s.sent == 1 and used is None


def test_the_retry_after_429_has_its_own_reservation(tmp_path: Path) -> None:
    s = Setup(tmp_path, reply=lambda _r: httpx.Response(429, headers={"retry-after": "1"}))
    with pytest.raises(AIUnavailableError):
        run_sync(router(s.upstream()).complete(REQUEST))
    assert s.sent == 2 and [used for _, used in s.rows()] == [None, None]


def test_a_fallback_has_its_own_reservation_or_is_refused(tmp_path: Path) -> None:
    s = Setup(tmp_path, reply=lambda _r: httpx.Response(500))
    s.limit = _with_amount(s, "0.003")  # one worst case fits, two do not
    with pytest.raises(AIUnavailableError):
        run_sync(router(s.upstream(), s.upstream()).complete(REQUEST))
    assert s.sent == 1 and len(s.rows()) == 1


def _with_amount(s: Setup, amount: str) -> DailyLimit:
    config = s.limit.config.model_copy(update={"amount": Decimal(amount)})
    return DailyLimit(config, s.limit._db, s.limit._pricing, lambda: NOON)  # noqa: SLF001


@pytest.mark.parametrize("order", [1, -1])
def test_a_limit_that_cannot_be_checked_is_not_hidden_by_an_empty_one(
    tmp_path: Path, order: int
) -> None:
    (tmp_path / "gone").mkdir()
    empty, gone = Setup(tmp_path, amount="0.001"), Setup(tmp_path / "gone")
    gone.path.unlink()
    chain = [empty.upstream(), gone.upstream()][::order]
    with pytest.raises(DailyLimitNotCheckedError):
        run_sync(router(*chain).complete(REQUEST))
    assert empty.sent == gone.sent == 0


def test_a_local_model_goes_on_without_money(tmp_path: Path) -> None:
    s = Setup(tmp_path, amount="0.001")
    chain = router(s.upstream(), FakeLLMUpstream(["local"]))
    assert run_sync(chain.complete(REQUEST)).text == "local"
    assert s.sent == 0


@pytest.mark.parametrize(
    ("client", "body", "micros"),
    [
        (
            OpenAICompatibleClient,  # reasoning that is only in the total
            {**OK, "usage": {**OK["usage"], "total_tokens": 155}},
            50 + 105 * 10,
        ),
        (
            AnthropicClient,
            {
                "content": [{"type": "text", "text": "hi"}],
                "usage": {
                    "input_tokens": 10,
                    "cache_creation_input_tokens": 20,
                    "cache_read_input_tokens": 30,
                    "output_tokens": 5,
                },
            },
            10 + 20 * 2 + 30 + 5 * 10,
        ),
        (
            GeminiClient,
            {
                "candidates": [{"content": {"parts": [{"text": "hi"}]}}],
                "usageMetadata": {
                    "promptTokenCount": 10,
                    "candidatesTokenCount": 5,
                    "thoughtsTokenCount": 7,
                    "totalTokenCount": 22,
                },
            },
            10 + 12 * 10,
        ),
    ],
)
def test_every_billed_token_is_counted(
    tmp_path: Path, client: Any, body: dict[str, Any], micros: int
) -> None:
    s = Setup(tmp_path, reply=answer(body))
    limit = s.limit.for_model((client.provider, "m"))
    endpoint = Endpoint(REMOTE, "m", KEY, "allowed_with_daily_limit", limit=limit)
    run_sync(client(endpoint, s.http).complete(REQUEST))
    assert [used for _, used in s.rows()] == [micros]


def test_the_dearest_input_price_is_the_worst_case_and_fractions_are_rounded_up() -> None:
    price = ModelPrice.model_validate({**PRICE, "cached_input_per_1m": "0.1"})
    assert worst_case_micros(price, 1000, 10) == 1000 * 2 + 10 * 10
    small = ModelPrice.model_validate({"input_per_1m": "0.15", "output_per_1m": "0.6"})
    assert worst_case_micros(small, 1, 1) == 1 and worst_case_micros(small, 10, 1) == 3


@pytest.mark.parametrize(
    "request_",
    [
        LLMRequest("draft", ("rules",), "question"),  # no tenant
        LLMRequest("draft", ("rules",), "question", max_tokens=0, tenant_id="t"),
        LLMRequest("draft", ("rules",), "ä" * 100_000, tenant_id="t"),  # 200,000 bytes and more
    ],
)
def test_a_call_without_a_known_worst_case_is_refused(tmp_path: Path, request_: LLMRequest) -> None:
    s = Setup(tmp_path, amount="100")
    with pytest.raises(DailyLimitNotCheckedError):
        run_sync(s.upstream().complete(request_))
    assert s.sent == 0 and s.rows() == []


def _lock(s: Setup, monkeypatch: pytest.MonkeyPatch) -> None:
    """Another program holds the write lock and does not give it back."""
    holder = sqlite3.connect(s.path, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    real = type(s.limit._db).connect  # noqa: SLF001

    def impatient(self: Any, profile: Any = "default") -> sqlite3.Connection:
        conn = real(self, profile)
        conn.execute("PRAGMA busy_timeout=10")
        return conn

    monkeypatch.setattr(type(s.limit._db), "connect", impatient)  # noqa: SLF001
    monkeypatch.setattr(s, "holder", holder, raising=False)  # keeps it open


def _overwrite(s: Setup, _monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (s.path, *s.path.parent.glob("money.db-*")):
        name.write_bytes(b"no database " * 500)


def _delete(s: Setup, _monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (s.path, *s.path.parent.glob("money.db-*")):
        name.unlink(missing_ok=True)


@pytest.mark.parametrize("damage", [_lock, _overwrite, _delete])
def test_a_store_that_cannot_be_used_means_no_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: Any
) -> None:
    s = Setup(tmp_path)
    damage(s, monkeypatch)
    with pytest.raises(DailyLimitNotCheckedError):
        run_sync(s.upstream().complete(REQUEST))
    assert s.sent == 0


def test_a_failed_settlement_keeps_the_answer_and_the_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = Setup(tmp_path)

    def reply(_request: httpx.Request) -> httpx.Response:
        _lock(s, monkeypatch)
        return httpx.Response(200, json=OK)

    s.reply = reply
    assert run_sync(s.upstream().complete(REQUEST)).text == "hello"
    assert [used for _, used in s.rows()] == [None]


def _hold(path: Path) -> sqlite3.Connection:
    """The write lock, as another process would hold it; ``close`` gives it back."""
    holder = sqlite3.connect(path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    return holder


async def _soon(condition: Callable[[], object]) -> None:
    async with asyncio.timeout(20):
        while not condition():
            await asyncio.sleep(0.01)


def test_a_locked_database_does_not_stop_the_other_runs(tmp_path: Path) -> None:
    s = Setup(tmp_path)

    async def scene() -> None:
        holder = _hold(s.path)
        call = asyncio.create_task(s.upstream().complete(REQUEST))
        for _ in range(20):  # impossible while the event loop waits for the lock
            await asyncio.sleep(0.01)
        assert not call.done() and s.sent == 0
        holder.close()
        assert (await call).text == "hello"

    run_sync(scene())
    assert [used for _, used in s.rows()] == [100]


def test_a_run_cancelled_while_it_reserves_sends_nothing_and_frees_nothing(tmp_path: Path) -> None:
    s = Setup(tmp_path)

    async def scene() -> None:
        entered = threading.Event()
        real = s.limit.reserve

        def reserve(call: Any) -> int:
            entered.set()
            return real(call)

        s.limit.reserve = reserve  # type: ignore[method-assign]
        holder = _hold(s.path)
        call = asyncio.create_task(s.upstream().complete(REQUEST))
        await _soon(entered.is_set)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        holder.close()

    run_sync(scene())  # returns when the worker threads are done
    assert s.sent == 0 and [used for _, used in s.rows()] == [None]


@pytest.mark.parametrize("queued", [False, True])
def test_a_run_cancelled_while_it_settles_is_still_settled(tmp_path: Path, queued: bool) -> None:
    """``queued``: no worker thread was free yet when the run was cancelled."""
    s = Setup(tmp_path)
    asked, release = threading.Event(), threading.Event()
    real = s.limit.settle

    def settle(reservation_id: int, micros: int) -> None:
        asked.set()
        release.wait(20)
        real(reservation_id, micros)

    s.limit.settle = settle  # type: ignore[method-assign]

    async def scene() -> None:
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))

        def reply(_request: httpx.Request) -> httpx.Response:
            if queued:
                loop.run_in_executor(None, release.wait, 20)
            return httpx.Response(200, json=OK)

        s.reply = reply
        call = asyncio.create_task(s.upstream().complete(REQUEST))
        if queued:
            await _soon(lambda: s.sent)
            await asyncio.sleep(0.1)
            assert not asked.is_set() and not call.done()
        else:
            await _soon(asked.is_set)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        release.set()

    run_sync(scene())
    assert [used for _, used in s.rows()] == [100]


def test_the_clock_cannot_bring_the_money_back(tmp_path: Path) -> None:
    s = Setup(tmp_path, amount="0.003", reply=lambda _r: httpx.Response(500))
    for back in (0, 1, 30):
        s.limit.clock = partial(lambda moment: moment, NOON - timedelta(days=back))
        with pytest.raises(LLMError):
            run_sync(s.upstream().complete(REQUEST))
    assert s.sent == 1
    s.limit.clock = lambda: NOON + timedelta(days=1)
    with pytest.raises(LLMError):
        run_sync(s.upstream().complete(REQUEST))
    assert s.sent == 2


def test_the_warning_comes_once_a_day(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    s = Setup(tmp_path, amount="0.011", reply=lambda _r: httpx.Response(500))
    said: list[int] = []
    while s.sent < 5:
        before = s.sent
        with pytest.raises(LLMError):
            run_sync(s.upstream().complete(REQUEST))
        said.append(sum("80% reached" in r.getMessage() for r in caplog.records))
        if s.sent == before:
            break
    assert said[0] == 0 and said[-1] == 1
    assert "question" not in caplog.text and "rules" not in caplog.text


def test_parallel_threads_never_spend_more_than_the_limit(tmp_path: Path) -> None:
    s = Setup(tmp_path, amount="0.02", reply=lambda _r: httpx.Response(500))
    lock, sent = threading.Lock(), [0]

    def reply(_request: httpx.Request) -> httpx.Response:
        with lock:
            sent[0] += 1
        return httpx.Response(500)

    def run() -> None:
        s_http = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        limit = s.limit.for_model(("openai_compatible", "m"))
        endpoint = Endpoint(REMOTE, "m", KEY, "allowed_with_daily_limit", limit=limit)
        client = OpenAICompatibleClient(endpoint, s_http)
        for _ in range(10):
            with pytest.raises(LLMError):
                run_sync(client.complete(REQUEST))

    threads = [threading.Thread(target=run) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    rows = s.rows()
    worst = rows[0][0]
    assert sent[0] == len(rows) == 20_000 // worst < 60
    assert sum(reserved for reserved, _ in rows) <= 20_000


CHILD = """
import asyncio, os, sys
import httpx
from saf_core.llm_router.contracts import LLMError, LLMRequest
from saf_core.llm_router.daily_limit import DailyLimit
from saf_core.llm_router.http import Endpoint, OpenAICompatibleClient
from saf_core.llm_router.pricing import PricingRegistry
import json
block, pricing, crash = json.loads(sys.argv[1]), json.loads(sys.argv[2]), sys.argv[3] == "crash"
sent = 0
def reply(request):
    global sent
    if crash:
        os._exit(9)  # the process dies while the request is on its way
    sent += 1
    return httpx.Response(500)
limit = DailyLimit.open(block, PricingRegistry.from_mapping(pricing))
model = limit.for_model(("openai_compatible", "m"))
endpoint = Endpoint(sys.argv[4], "m", sys.argv[5], "allowed_with_daily_limit", limit=model)
http = httpx.AsyncClient(transport=httpx.MockTransport(reply))
client = OpenAICompatibleClient(endpoint, http)
request = LLMRequest("draft", ("rules",), "question", max_tokens=100, tenant_id="t")
print("ready", flush=True)
sys.stdin.readline()
for _ in range(15):
    try:
        asyncio.run(client.complete(request))
    except LLMError:
        pass
print(sent)
"""


def _child(path: Path, amount: str, mode: str) -> subprocess.Popen[str]:
    block = {"amount": amount, "currency": "EUR", "database": str(path)}
    args = [json.dumps(block), json.dumps(PRICING), mode, REMOTE, KEY]
    child = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", CHILD, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert child.stdout is not None and child.stdout.readline().strip() == "ready"
    return child


def _db_rows(path: Path) -> list[tuple[int, int | None]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT reserved_micros, used_micros FROM model_spend").fetchall()
    finally:
        conn.close()


def test_two_processes_never_spend_more_than_the_limit(tmp_path: Path) -> None:
    path = tmp_path / "money.db"
    children = [_child(path, "0.02", "run") for _ in range(2)]
    for child in children:
        assert child.stdin is not None
        child.stdin.write("go\n")
        child.stdin.flush()
    sent = [int(child.communicate(timeout=60)[0]) for child in children]
    rows = _db_rows(path)
    assert sum(sent) == len(rows) == 20_000 // rows[0][0] < 30
    assert sum(reserved for reserved, _ in rows) <= 20_000


def test_a_process_that_dies_during_a_call_frees_no_money(tmp_path: Path) -> None:
    path = tmp_path / "money.db"
    child = _child(path, "0.003", "crash")
    child.communicate("go\n", timeout=60)
    assert child.returncode == 9
    [(_, used)] = _db_rows(path)
    assert used is None
    after = _child(path, "0.003", "run")
    assert int(after.communicate("go\n", timeout=60)[0]) == 0
    assert len(_db_rows(path)) == 1


# ------------------------------------------------------------------ configuration


def _block(tmp_path: Path, **changes: Any) -> dict[str, Any]:
    limit = {"amount": "5.00", "currency": "EUR", "database": str(tmp_path / "money.db")}
    block: dict[str, Any] = {
        "provider": "openai_compatible",
        "model": "m",
        "base_url": REMOTE,
        "api_key_env": KEY,
        "paid_calls": "allowed_with_daily_limit",
        "pricing": PRICING,
        "daily_limit": limit,
    }
    limit |= changes.pop("limit", {})
    return {k: v for k, v in {**block, **changes}.items() if v is not None}


def _tiers(block: dict[str, Any]) -> dict[str, Any]:
    names = ("provider", "model", "base_url", "api_key_env")
    upstream = {k: block[k] for k in names if k in block}
    rest = {k: v for k, v in block.items() if k not in names}
    return {**rest, "tiers": {"reasoning": [upstream]}}


SHAPES = pytest.mark.parametrize("shape", [dict, _tiers])


def _build(block: dict[str, Any]) -> LLMClient:
    return create_llm_client(block, llm_provider_breakers())


@SHAPES
def test_a_complete_configuration_starts(
    tmp_path: Path, shape: Any, caplog: pytest.LogCaptureFixture
) -> None:
    client = _build(shape(_block(tmp_path)))
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
    with pytest.raises(DailyLimitNotCheckedError, match="tenant"):  # no network in this test
        run_sync(client.complete(LLMRequest("draft", ("rules",), "question")))


@SHAPES
@pytest.mark.parametrize(
    "changes",
    [
        {"daily_limit": None},
        {"pricing": None},
        {"model": "without-a-price"},
        {"pricing": {**PRICING, "models": {"openai_compatible/m": {**PRICE, "input_per_1m": 0}}}},
        {"pricing": {**PRICING, "models": {"openai_compatible/m": {**PRICE, "output_per_1m": 0}}}},
        {"pricing": {**PRICING, "currency": "USD"}},
        {"paid_calls": "allowed_without_limit"},  # the limit would only look like one
        {"provider": "ollama", "model": "m:cloud", "base_url": None},
        *(
            {"limit": wrong}
            for wrong in (
                {"amount": 5.0},
                {"amount": True},
                {"amount": "0"},
                {"amount": "-1"},
                {"amount": "NaN"},
                {"amount": "Infinity"},
                {"amount": "0.0000001"},
                {"amount": "five"},
                {"currency": "GBP"},
                {"database": "money.db"},
                {"database": None},
                {"warn_at_percent": 0},
                {"warn_at_percent": 101},
                {"max_input_bytes": 5_000_000},
                {"unknown": 1},
            )
        ),
    ],
)
def test_an_incomplete_configuration_does_not_start(
    tmp_path: Path, shape: Any, changes: dict[str, Any]
) -> None:
    with pytest.raises(LLMError):
        _build(shape(_block(tmp_path, **changes)))


@SHAPES
def test_a_provider_that_writes_a_cache_needs_that_price(tmp_path: Path, shape: Any) -> None:
    models = {"anthropic/m": {"input_per_1m": "1", "output_per_1m": "10"}}
    block = _block(tmp_path, provider="anthropic", pricing={**PRICING, "models": models})
    with pytest.raises(LLMError, match="cache_write_per_1m"):
        _build(shape(block))


@SHAPES
def test_the_block_stays_the_default_with_a_limit_in_the_file(tmp_path: Path, shape: Any) -> None:
    client = _build(shape(_block(tmp_path, paid_calls=None)))
    with pytest.raises(PaidCallRefusedError, match="paid calls are blocked"):
        run_sync(client.complete(REQUEST))
    assert not (tmp_path / "money.db").exists()


def test_the_setting_alone_opens_nothing() -> None:
    assert Endpoint(REMOTE, "m", KEY, "allowed_with_daily_limit").is_refused()


@SHAPES
def test_a_free_model_needs_no_price_and_no_money(tmp_path: Path, shape: Any) -> None:
    block = _block(tmp_path, provider="ollama", model="local", base_url=None)
    _build(shape(block))
    assert _db_rows(tmp_path / "money.db") == []


# ------------------------------------------------------------------ a whole run


def _run(tmp_path: Path, s: Setup) -> tuple[Harness, Any]:
    ticket = make_ticket("t1", "Cannot connect", "querySrv ENOTFOUND _db._tcp.example.test")
    h = Harness(tmp_path, [ticket])
    h.runner.llm = router(s.upstream())
    return h, h.run("t1")


def test_a_run_without_money_writes_its_note_without_ai(tmp_path: Path) -> None:
    s = Setup(tmp_path, amount="0.001")
    h, out = _run(tmp_path, s)
    assert out.outcome == "SUCCEEDED" and s.sent == 0 and len(h.notes("t1")) == 1
    assert out.decision.action == "AUTO_INTERNAL_NOTE" and out.error_code == "DAILY_LIMIT_REACHED"
    assert "daily_limit_reached" in out.flags and "daily_limit_reached" in h.notes("t1")[0]
    [row] = h.rows("SELECT decision_json FROM audit_trail_decisions")
    record = json.loads(row["decision_json"])
    assert record["degraded_mode"] == "daily_limit_reached"
    assert "ENOTFOUND" not in row["decision_json"]


def test_a_run_whose_limit_cannot_be_checked_goes_to_a_person(tmp_path: Path) -> None:
    s = Setup(tmp_path)
    s.path.unlink()
    h, out = _run(tmp_path, s)
    assert s.sent == 0 and out.decision.action == "HITL_PAUSE"
    assert out.error_code == "DAILY_LIMIT_NOT_CHECKED"
    assert "daily_limit_not_checked" in h.notes("t1")[0]


def test_a_run_pays_from_the_budget_of_its_tenant(tmp_path: Path) -> None:
    s = Setup(tmp_path, amount="1")
    _run(tmp_path, s)
    conn = sqlite3.connect(s.path)
    assert s.sent > 0
    assert conn.execute("SELECT DISTINCT tenant_id FROM model_spend").fetchall() == [(TENANT,)]
    conn.close()


# ------------------------------------------------------------------ saf-cli spend today


def _saf_yaml(tmp_path: Path, limit: dict[str, Any] | None) -> list[str]:
    path = tmp_path / "saf.yaml"
    path.write_text(json.dumps({"llm": {"daily_limit": limit}}), encoding="utf-8")
    return ["spend", "today", "--tenant", "t", "--config", str(path)]


def test_the_command_shows_the_day_and_changes_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    s = Setup(tmp_path)
    s.limit.clock = lambda: datetime.now(UTC)
    run_sync(s.upstream().complete(REQUEST))
    s.reply = lambda _r: httpx.Response(500)
    with pytest.raises(LLMError):
        run_sync(s.upstream().complete(REQUEST))
    rows = s.rows()
    limit = {"amount": "0.01", "currency": "EUR", "database": str(s.path), "warn_at_percent": 20}
    assert saf_cli(_saf_yaml(tmp_path, limit)) == 0
    shown = json.loads(capsys.readouterr().out)
    reserved = rows[1][0]
    assert shown["used"] == "0.000100" and shown["limit"] == "0.010000"
    assert shown["reserved"] == f"0.{reserved:06d}" and shown["left"] == f"0.{9900 - reserved:06d}"
    assert shown["warning"] is True and shown["paid_calls"] == "refused"
    assert s.rows() == rows


def test_the_command_creates_no_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "none.db"
    limit = {"amount": "1", "currency": "EUR", "database": str(path)}
    for given in (limit, {**limit, "amount": 1.5}, None):
        assert saf_cli(_saf_yaml(tmp_path, given)) == 2
        assert json.loads(capsys.readouterr().err)["ok"] is False
    assert not path.exists()
