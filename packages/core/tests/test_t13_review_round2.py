"""T-13 review round 2: regression tests (they fail on e15c370).

R2-1 an open adapter breaker during a model read is a refused tool call (HITL), not a FAILED run;
R2-2 a human change in the same second as the bot's note is not an echo; R2-3 a bug in our own
NORMALIZE code (PII/topic/SLA) is an INTERNAL_ERROR, not a dead-lettered ticket.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import AUTH, KNOWLEDGE, REF, as_json, make_db, run_sync, settings
from core_testkit import ticket as make_ticket
from saf_adapter_sdk import CanonicalAuditEvent, CanonicalTicketBundle
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core import AgentRunner, TicketEvent
from saf_core.gateway.circuit_breaker import CircuitState
from saf_core.gateway.echo_filter import EchoCheck, is_echo
from saf_core.gateway.egress import egress_adapter_breakers
from saf_core.llm_router.fake import rule_based_responder
from saf_core.llm_router.router import FakeLLMClient, LLMRequest

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
TICKET = make_ticket("t_r2", "Cannot connect to the cluster", SRV)


# ------------------------------------------------------------------ R2-1
def test_r2_1_open_adapter_breaker_on_a_model_read_goes_to_a_human(tmp_path: Path) -> None:
    # No customer graph: get_customer_context is not read in INGEST, so the model's call to it
    # is the first adapter call after the breaker opened.
    adapter = FakeAdapter(tickets=[TICKET], knowledge=KNOWLEDGE, customer_context=False)
    now = [0.0]
    breakers = egress_adapter_breakers(clock=lambda: now[0])

    def respond(request: LLMRequest) -> str:
        if request.purpose == "investigate":
            breaker = breakers.get(AUTH.tenant_id)
            for _ in range(5):  # the helpdesk starts failing while the model investigates
                breaker._record_failure()  # noqa: SLF001 - test-only
            assert breaker.state == CircuitState.OPEN
            return as_json({"tool_calls": [{"tool": "get_customer_context", "args": {}}]})
        if request.purpose == "triage":
            now[0] += 30  # the cooldown passes before the hand-off note is written (probes)
        return rule_based_responder(request)

    runner = AgentRunner(adapter, make_db(tmp_path), settings(), FakeLLMClient(respond))
    runner.egress_breakers = breakers
    runner._static = dataclasses.replace(  # noqa: SLF001 - offer the adapter-backed read tool
        runner._static,  # noqa: SLF001
        read_tools=(*runner._static.read_tools, "get_customer_context"),  # noqa: SLF001
    )
    run_sync(runner.sync_knowledge(AUTH))
    out = run_sync(runner.run(TicketEvent(event_id="ev1", ticket_id="t_r2"), AUTH, REF))
    assert out.error_code != "EGRESS_CIRCUIT_OPEN"
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"
    assert "model_tool_call_refused" in out.decision.reasons
    assert out.outcome == "SUCCEEDED" and adapter.post_calls == 1  # the note for the human


# ------------------------------------------------------------------ R2-2
def _bundle() -> CanonicalTicketBundle:
    note = {
        "entry_id": "n1",
        "kind": "internal_note",
        "body": "x",
        "is_agent_action": True,
        "correlation_id": "saf-a",
        "created_at": REF,
    }
    return CanonicalTicketBundle.model_validate(
        {
            "ticket_id": "t1",
            "subject": "s",
            "status_ref": "open",
            "created_at": REF,
            "updated_at": REF,
            "version_token": "1",
            "entries": [note],
        }
    )


def _status_change(at_seconds: float) -> CanonicalAuditEvent:
    return CanonicalAuditEvent(
        event_id="a1",
        ticket_id="t1",
        event_type="status_change",
        field="status",
        actor_ref="staff_1",
        occurred_at=REF + timedelta(seconds=at_seconds),
    )


def test_r2_2_same_second_human_change_is_not_an_echo() -> None:
    check = EchoCheck("bot_1", "saf-a")
    assert not is_echo(_bundle(), [_status_change(0)], check)  # same timestamp: process
    assert is_echo(_bundle(), [_status_change(-1)], check)  # older change: still an echo


# ------------------------------------------------------------------ R2-3
def test_r2_3_bug_in_our_normalize_code_is_internal_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = AgentRunner(
        FakeAdapter(tickets=[TICKET], knowledge=KNOWLEDGE), make_db(tmp_path), settings(), None
    )

    def broken(*_args: Any) -> Any:
        raise ValueError("bug in the topic detector")

    monkeypatch.setattr("saf_core.fsm.runner.guess_topic", broken)
    with pytest.raises(ValueError):
        run_sync(runner.run(TicketEvent(event_id="ev1", ticket_id="t_r2"), AUTH, REF))
    conn = runner.store._db.connect()  # noqa: SLF001
    try:
        rows = conn.execute("SELECT fsm_state, error_code FROM workflow_runs").fetchall()
    finally:
        conn.close()
    assert [tuple(r) for r in rows] == [("DONE", "INTERNAL_ERROR")]


def test_r2_3_partner_bad_entry_text_is_still_a_parse_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = AgentRunner(
        FakeAdapter(tickets=[TICKET], knowledge=KNOWLEDGE), make_db(tmp_path), settings(), None
    )

    def undecodable(*_: object) -> str:
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "FAKE_ invalid start byte")

    monkeypatch.setattr("saf_core.fsm.runner.read_body", undecodable)
    out = run_sync(runner.run(TicketEvent(event_id="ev1", ticket_id="t_r2"), AUTH, REF))
    assert out.outcome == "FAILED" and out.error_code == "TICKET_PARSE_ERROR"
