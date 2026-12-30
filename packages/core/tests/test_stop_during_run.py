"""The AI is switched off, or the time is used up, while a run is working."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, cast

import pytest
from core_testkit import Harness, rule_based, run_sync, settings, ticket
from saf_core.llm_router.contracts import LLMRequest, LLMResponse
from saf_core.llm_router.kill_switch import OrgKillSwitch
from saf_core.models import RunOutcome

TICKET = ticket("t_1", "Cannot connect", "querySrv ENOTFOUND _db._tcp.cluster0.example.test")


class Watched:
    """The usual rule-based model; ``after`` runs when it has answered."""

    def __init__(self) -> None:
        self.inner = rule_based()
        self.model_id = self.inner.model_id
        self.purposes: list[str] = []
        self.after: Any = lambda purpose: None
        self.sleeps = 0.0

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.purposes.append(request.purpose)
        await asyncio.sleep(self.sleeps)
        answer = await self.inner.complete(request)
        self.after(request.purpose)
        return answer


def switch(path: Path, on: bool) -> None:
    path.write_text(json.dumps({"default": {"ai_enabled": on}}), encoding="utf-8")


def bench(tmp_path: Path, **core: Any) -> tuple[Harness, Watched, Path]:
    model = Watched()
    h = Harness(tmp_path, [dict(TICKET)], llm=cast(Any, model), core=settings(**core))
    file = tmp_path / "switch.yaml"
    switch(file, True)
    h.runner.kill_switch = OrgKillSwitch(file)
    return h, model, file


def a_person_gets_it(h: Harness, out: RunOutcome, reason: str) -> str:
    assert out.outcome == "SUCCEEDED" and out.decision is not None
    assert out.decision.action == "HITL_PAUSE" and reason in out.decision.reasons
    assert len(h.notes("t_1")) == 1
    note = h.notes("t_1")[0]
    assert "Draft reply" not in note and "Hand-off" not in note
    return note


@pytest.mark.parametrize("last", ["investigate", "triage", "draft"])
def test_no_model_call_starts_after_the_switch(tmp_path: Path, last: str) -> None:
    h, model, file = bench(tmp_path)
    model.after = lambda purpose: switch(file, False) if purpose == last else None
    out = h.run("t_1")
    assert model.purposes[-1] == last
    note = a_person_gets_it(h, out, "switched_off_during_run")
    assert "kill_switch" in out.flags and "kill_switch" in note
    assert out.error_code == "SWITCHED_OFF"


def test_switched_off_directly_before_the_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every model call is over, and the switch is turned while the ledger looks for the note."""
    h, _, file = bench(tmp_path)
    look = h.adapter.find_note_by_correlation_id

    async def look_and_switch_off(*args: Any) -> Any:
        switch(file, False)
        return await look(*args)

    monkeypatch.setattr(h.adapter, "find_note_by_correlation_id", look_and_switch_off)
    a_person_gets_it(h, h.run("t_1"), "switched_off_during_run")
    assert h.adapter.post_calls == 1


def test_a_run_that_was_off_from_the_start_is_no_case_for_a_person(tmp_path: Path) -> None:
    h, model, file = bench(tmp_path)
    switch(file, False)
    out = h.run("t_1")
    assert model.purposes == [] and out.decision is not None
    assert out.decision.action == "AUTO_INTERNAL_NOTE" and out.degraded_mode == "kill_switch"


def test_slow_model_calls_end_the_run_at_its_limit(tmp_path: Path) -> None:
    h, model, _ = bench(tmp_path)
    now = [0.0]
    h.runner.clock = lambda: now[0]
    model.after = lambda purpose: now.__setitem__(0, now[0] + 28.0)
    out = h.run("t_1")
    assert len(model.purposes) == 2  # 4 seconds are left: too little for another call
    note = a_person_gets_it(h, out, "run_time_limit")
    assert out.error_code == "RUN_TIME_LIMIT" and "time_limit" in out.flags and "time_limit" in note


def test_a_model_that_does_not_answer_is_not_waited_for(tmp_path: Path) -> None:
    h, model, _ = bench(tmp_path, budget_wall_clock_sec=0.5)
    model.sleeps = 30.0
    out = run_sync(asyncio.wait_for(_run(h), timeout=10))
    a_person_gets_it(h, out, "run_time_limit")
    assert len(model.purposes) == 1


async def _run(h: Harness) -> RunOutcome:
    return await asyncio.to_thread(h.run, "t_1")


def test_a_timeout_of_the_model_itself_is_no_time_limit(tmp_path: Path) -> None:
    h, model, _ = bench(tmp_path)

    def fails(purpose: str) -> None:
        raise TimeoutError

    model.after = fails
    with pytest.raises(TimeoutError):
        h.run("t_1")
    row = h.rows("SELECT error_code FROM workflow_runs")[0]
    assert row["error_code"] == "INTERNAL_ERROR"
