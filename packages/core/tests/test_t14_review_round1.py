"""T-14 review round 1: regression tests (they fail on f276406).

R1-1 the kill switch hot-reloads and ``SAF_AI_ENABLED`` applies through the real construction path
(``load_core_settings`` → ``AgentRunner``), with no attribute set by hand;
R1-2 ``enforce_eu_or_local_only`` also guards the single-client ``llm`` block;
R1-3 per-ticket data in the static prompt prefix is a controlled, audited hand-off (no model call,
no re-raise), and every purpose's static blocks are checked at start-up.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from core_testkit import AUTH, KNOWLEDGE, REF, Harness, make_db, rule_based, run_sync, settings
from core_testkit import ticket as make_ticket
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core import AgentRunner, RunOutcome, TicketEvent
from saf_core.config import load_config, load_core_settings
from saf_core.llm_router import prompts
from saf_core.llm_router.contracts import DataResidencyViolationError, Purpose
from saf_core.llm_router.kill_switch import KILL_SWITCH_ENV
from saf_core.llm_router.prompt_layout import PrefixLeakError
from saf_core.llm_router.router import FakeLLMClient, create_llm_client

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."


def tickets(n: int) -> list[dict[str, Any]]:
    return [
        make_ticket(f"t_{i}", "SRV lookup broken", SRV, contact=f"contact_{i}", org=f"org_{i}")
        for i in range(n)
    ]


def write_switch(path: Path, default: bool) -> None:
    path.write_text(json.dumps({"default": {"ai_enabled": default}}), encoding="utf-8")


def configured_runner(
    tmp_path: Path, core: dict[str, Any], n: int
) -> tuple[AgentRunner, FakeLLMClient]:
    """``saf.yaml`` → ``load_core_settings`` → ``AgentRunner``, as a host builds it."""
    (tmp_path / "saf.yaml").write_text(yaml.safe_dump({"core": core}), encoding="utf-8")
    core_settings = load_core_settings(load_config(tmp_path / "saf.yaml", env={}))
    llm = rule_based()
    adapter = FakeAdapter(tickets=tickets(n), knowledge=KNOWLEDGE)
    runner = AgentRunner(adapter, make_db(tmp_path), core_settings, llm)
    run_sync(runner.sync_knowledge(AUTH))
    return runner, llm


def run(runner: AgentRunner, ticket_id: str) -> RunOutcome:
    event = TicketEvent(event_id="ev1", ticket_id=ticket_id)
    return run_sync(runner.run(event, AUTH, REF))


# ------------------------------------------------------------------ R1-1
def test_r1_1_file_edit_applies_to_the_next_ticket_without_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(KILL_SWITCH_ENV, raising=False)
    switch = tmp_path / "kill_switch.yaml"
    write_switch(switch, True)
    runner, llm = configured_runner(tmp_path, {"kill_switch_file": "kill_switch.yaml"}, 3)
    assert run(runner, "t_0").llm_calls > 0
    calls = len(llm.requests)
    write_switch(switch, False)  # edited while the process runs
    off = run(runner, "t_1")
    assert off.degraded_mode == "kill_switch" and len(llm.requests) == calls
    write_switch(switch, True)
    assert run(runner, "t_2").llm_calls > 0


@pytest.mark.parametrize("with_file", [True, False])
def test_r1_1_environment_switches_ai_off_in_every_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_file: bool
) -> None:
    monkeypatch.delenv(KILL_SWITCH_ENV, raising=False)
    core: dict[str, Any] = {}
    if with_file:
        write_switch(tmp_path / "kill_switch.yaml", True)
        core["kill_switch_file"] = "kill_switch.yaml"
    runner, llm = configured_runner(tmp_path, core, 2)
    assert run(runner, "t_0").llm_calls > 0
    calls = len(llm.requests)
    monkeypatch.setenv(KILL_SWITCH_ENV, "false")  # set on the running process
    off = run(runner, "t_1")
    assert off.degraded_mode == "kill_switch" and len(llm.requests) == calls


def test_r1_1_environment_cannot_switch_ai_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_switch(tmp_path / "kill_switch.yaml", False)
    monkeypatch.setenv(KILL_SWITCH_ENV, "true")
    runner, llm = configured_runner(tmp_path, {"kill_switch_file": "kill_switch.yaml"}, 1)
    assert run(runner, "t_0").degraded_mode == "kill_switch" and llm.requests == []


# ------------------------------------------------------------------ R1-2
def _single(**extra: Any) -> dict[str, Any]:
    return {"provider": "anthropic", "model": "m", "api_key_env": "SAF_R1_FAKE_KEY", **extra}


def test_r1_2_eu_guard_applies_to_the_single_client_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SAF_R1_FAKE_KEY", "FAKE_r1_api_key_0123456789")
    guarded = {"enforce_eu_or_local_only": True, "eu_hosts": ["llm-eu.example.test"]}
    with pytest.raises(DataResidencyViolationError):  # built-in default URL is not EU-listed
        create_llm_client(_single(**guarded))
    with pytest.raises(DataResidencyViolationError):
        create_llm_client(_single(base_url="https://llm-us.example.test", **guarded))
    eu = create_llm_client(_single(base_url="https://llm-eu.example.test", **guarded))
    local = create_llm_client({"provider": "ollama", "model": "m", **guarded})
    assert (eu.model_id, local.model_id) == ("m", "m")
    assert create_llm_client(_single()).model_id == "m"  # the guard is opt-in


# ------------------------------------------------------------------ R1-3
LEAKY_ID = "ticket-000777"


def test_r1_3_ticket_data_in_the_static_prefix_goes_to_a_human(tmp_path: Path) -> None:
    rubric = f"Escalate anything similar to {LEAKY_ID} to L2."
    data = [
        make_ticket(LEAKY_ID, "SRV lookup broken", SRV),
        make_ticket("t_ok", "SRV lookup broken", SRV, contact="contact_b", org="org_b"),
    ]
    llm = rule_based()
    h = Harness(tmp_path, data, llm, core=settings(rubric=rubric))
    out = h.run(LEAKY_ID)
    assert llm.requests == [] and out.llm_calls == 0  # nothing was sent
    assert (out.outcome, out.error_code) == ("SUCCEEDED", "PROMPT_PREFIX_LEAK")
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"
    assert "prompt_prefix_leak" in out.decision.reasons
    assert out.degraded_mode == "prompt_guard" and "prompt_prefix_leak" in out.flags
    assert "SLA:" in h.notes(LEAKY_ID)[-1]
    row = h.rows("SELECT decision_json FROM audit_trail_decisions WHERE run_id = ?", (out.run_id,))
    assert json.loads(row[-1]["decision_json"])["error_code"] == "PROMPT_PREFIX_LEAK"
    assert h.run("t_ok").llm_calls > 0  # the queue continues; other tickets use the model


def test_r1_3_static_blocks_of_every_purpose_are_checked_at_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = prompts.schema_block

    def leaky(purpose: Purpose) -> str:  # only the hand-off prompt carries an address (R2)
        return original(purpose) + (" contact: l2@example.test" if purpose == "handoff" else "")

    monkeypatch.setattr(prompts, "schema_block", leaky)
    with pytest.raises(PrefixLeakError):
        Harness(tmp_path, [], rule_based(), core=settings())
