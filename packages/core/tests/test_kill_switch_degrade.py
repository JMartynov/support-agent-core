"""T-14 FSM integration: AI_UNAVAILABLE degradation, Org AI Kill-Switch (per tenant, hot reload),
cost columns in ``workflow_runs`` and breaker independence (TC-14-06, 07, 08, 10, 14).

The model is a chain of ``FakeLLMUpstream``s behind an ``LLMRouter``; no network, injected clocks.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from core_testkit import AUTH, REF, Harness, run_sync
from core_testkit import ticket as make_ticket
from saf_core import AuthContext, RunOutcome, TicketEvent
from saf_core.gateway.circuit_breaker import CircuitState
from saf_core.gateway.egress import egress_adapter_breakers
from saf_core.llm_router.breakers import llm_provider_breakers
from saf_core.llm_router.fake import rule_based_responder
from saf_core.llm_router.kill_switch import KILL_SWITCH_ENV, OrgKillSwitch
from saf_core.llm_router.pricing import PricingRegistry
from saf_core.llm_router.router import LLMRouter, RouterOptions
from saf_core.llm_router.upstreams import FakeIdentity, FakeLLMUpstream, http_error

SRV = "Connecting with an SRV string fails: querySrv ENOTFOUND _db._tcp.cluster0.example.test."
TICKETS = [
    make_ticket("t_a", "Cannot connect to the cluster", SRV),
    make_ticket("t_b", "SRV lookup broken", SRV, contact="contact_b", org="org_b"),
]


def down(model: str, region: str = "eu") -> FakeLLMUpstream:
    return FakeLLMUpstream([http_error(503)], FakeIdentity("openai_compatible", model, region))


def healthy(provider: str = "openai_compatible", *, local: bool = False) -> FakeLLMUpstream:
    identity = FakeIdentity(provider, "model-eu", "eu", local)
    return FakeLLMUpstream(rule_based_responder, identity)


def extra_tickets(n: int) -> list[dict[str, Any]]:
    return [
        make_ticket(f"t_x{i}", "SRV lookup broken", SRV, contact=f"contact_x{i}", org=f"org_x{i}")
        for i in range(n)
    ]


def harness(tmp_path: Path, chain: Sequence[FakeLLMUpstream], **kw: Any) -> Harness:
    h = Harness(tmp_path, [dict(t) for t in TICKETS] + extra_tickets(kw.pop("extra", 0)))
    breakers = llm_provider_breakers(clock=lambda: 0.0)
    h.runner.llm = LLMRouter({"reasoning": list(chain)}, RouterOptions(breakers=breakers, **kw))
    return h


def requests(chain: Sequence[FakeLLMUpstream]) -> int:
    return sum(len(u.requests) for u in chain)


def audit_record(h: Harness, run_id: str) -> dict[str, Any]:
    rows = h.rows("SELECT decision_json FROM audit_trail_decisions WHERE run_id = ?", (run_id,))
    return dict(json.loads(rows[-1]["decision_json"]))


def assert_deterministic_note(h: Harness, out: RunOutcome, ticket_id: str) -> str:
    assert out.outcome == "SUCCEEDED" and out.note_id is not None  # the ticket is not lost
    assert out.sla is not None and out.kb_ids == ["kb_dns_srv_01"]  # SLA + FTS5 links
    note = h.notes(ticket_id)[-1]
    assert "SLA: waiting_client_min=" in note and "Knowledge: kb_dns_srv_01" in note
    return note


# ------------------------------------------------------------------ TC-14-06
def test_tc_14_06_all_upstreams_down_degrades_to_a_human(tmp_path: Path) -> None:
    chain = [down("model-eu"), down("model-eu", "eu2"), down("model-other")]
    h = harness(tmp_path, chain)
    out = h.run("t_a")
    assert (out.degraded_mode, out.error_code) == ("ai_unavailable", "AI_UNAVAILABLE")
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"
    assert "ai_unavailable" in out.decision.reasons and "ai_unavailable" in out.flags
    note = assert_deterministic_note(h, out, "t_a")
    assert "Draft reply" not in note and "ai_unavailable" in note
    row = h.rows("SELECT fsm_state, error_code, degraded_mode FROM workflow_runs")[0]
    assert row == {"fsm_state": "DONE", "error_code": "AI_UNAVAILABLE", "degraded_mode": 1}
    assert audit_record(h, out.run_id)["degraded_mode"] == "ai_unavailable"
    assert requests(chain) == 3  # the first model call tried every candidate once
    assert out.llm_calls == 0


def test_tc_14_06_partner_open_breakers_degrade_without_calls_and_the_queue_continues(
    tmp_path: Path,
) -> None:
    chain = [down("model-eu"), down("model-other")]
    h = harness(tmp_path, chain)
    router = h.runner.llm
    assert isinstance(router, LLMRouter)
    for upstream in chain:  # both breakers are already OPEN
        breaker = router.breaker(upstream)
        for _ in range(5):
            breaker._record_failure()  # noqa: SLF001 - test-only
        assert breaker.state == CircuitState.OPEN
    outs = [h.run("t_a"), h.run("t_b")]  # one ticket after the other: the loop does not crash
    assert requests(chain) == 0
    for out, ticket_id in zip(outs, ("t_a", "t_b"), strict=True):
        assert out.error_code == "AI_UNAVAILABLE"
        assert_deterministic_note(h, out, ticket_id)


def other_topic_triage(request: Any) -> str:
    """Triage answers a topic that differs from the keyword guess (``connectivity_dns``)."""
    if request.purpose == "triage":
        return json.dumps({"kind": "triage", "topic": "data_export", "needs_handoff": False})
    return rule_based_responder(request)


def test_tc_14_06_partner_a_later_failure_drops_partial_model_output(tmp_path: Path) -> None:
    def flaky(request: Any) -> str:
        if request.purpose == "draft":  # triage answered, then the provider went down
            raise http_error(503)
        return other_topic_triage(request)

    h = harness(tmp_path, [FakeLLMUpstream(flaky, FakeIdentity(model_id="model-eu"))])
    out = h.run("t_a")
    assert out.degraded_mode == "ai_unavailable" and out.handoff is None
    assert out.topic == "connectivity_dns"  # the model's triage was dropped: deterministic topic
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"
    note = h.notes("t_a")[-1]
    assert "Topic: connectivity_dns" in note and "data_export" not in note
    assert "Draft reply" not in note


def test_tc_14_06_partner_failure_in_the_grounding_retry_drops_the_draft(tmp_path: Path) -> None:
    drafts = {"n": 0}
    invented = {"kind": "draft", "text": "Check KB-9999 first.", "cited_kb_ids": []}

    def flaky(request: Any) -> str:
        if request.purpose != "draft":
            return other_topic_triage(request)
        drafts["n"] += 1
        if drafts["n"] == 1:  # an ungrounded draft exists …
            return json.dumps({**invented, "cited_template_ids": []})
        raise http_error(503)  # … and the grounding retry finds the provider down

    h = harness(tmp_path, [FakeLLMUpstream(flaky, FakeIdentity(model_id="model-eu"))])
    out = h.run("t_a")
    assert drafts["n"] == 2 and out.degraded_mode == "ai_unavailable"
    assert out.grounding is None and out.topic == "connectivity_dns"
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"
    assert "ungrounded_entities" not in out.decision.reasons
    note = h.notes("t_a")[-1]
    assert "KB-9999" not in note and "Draft reply" not in note


# ------------------------------------------------------------------ TC-14-07
def write_switch(path: Path, tenants: dict[str, bool], default: bool = True) -> None:
    data = {
        "version": 1,
        "default": {"ai_enabled": default},
        "tenants": {t: {"ai_enabled": v} for t, v in tenants.items()},
    }
    path.write_text(json.dumps(data), encoding="utf-8")  # JSON is valid YAML


TENANT_A = AuthContext(tenant_id="tenant_a", acl_scopes=AUTH.acl_scopes, staff_ref="staff_1")
TENANT_B = AuthContext(tenant_id="tenant_b", acl_scopes=AUTH.acl_scopes, staff_ref="staff_1")


def run_as(h: Harness, auth: AuthContext, ticket_id: str, event_id: str = "ev1") -> RunOutcome:
    run_sync(h.runner.sync_knowledge(auth))
    return run_sync(h.runner.run(TicketEvent(event_id=event_id, ticket_id=ticket_id), auth, REF))


def test_tc_14_07_kill_switch_is_per_tenant(tmp_path: Path) -> None:
    switch = tmp_path / "kill_switch.yaml"
    write_switch(switch, {"tenant_a": False, "tenant_b": True})
    upstream = healthy()
    h = harness(tmp_path, [upstream])
    h.runner.kill_switch = OrgKillSwitch(switch, env=dict)
    off = run_as(h, TENANT_A, "t_a")
    assert requests([upstream]) == 0 and off.llm_calls == 0  # 0 LLM calls
    assert off.degraded_mode == "kill_switch" and "kill_switch" in off.flags
    assert off.error_code is None
    assert_deterministic_note(h, off, "t_a")  # SLA + FTS5 still added
    on = run_as(h, TENANT_B, "t_b")
    assert on.degraded_mode is None and on.llm_calls > 0
    assert requests([upstream]) == on.llm_calls


def test_tc_14_07_partner_environment_can_only_switch_ai_off(tmp_path: Path) -> None:
    switch = tmp_path / "kill_switch.yaml"
    write_switch(switch, {"tenant_a": False})
    off_env = OrgKillSwitch(switch, env=lambda: {KILL_SWITCH_ENV: "false"})
    on_env = OrgKillSwitch(switch, env=lambda: {KILL_SWITCH_ENV: "true"})
    assert not off_env.is_ai_enabled("tenant_b")  # env off wins over the file
    assert on_env.is_ai_enabled("tenant_b") and not on_env.is_ai_enabled("tenant_a")


@pytest.mark.parametrize("content", ["", "tenants: [", "- a list", "default: {ai_enabled: maybe}"])
def test_tc_14_07_partner_bad_or_missing_file_fails_closed(tmp_path: Path, content: str) -> None:
    switch = tmp_path / "kill_switch.yaml"
    assert not OrgKillSwitch(switch, env=dict).is_ai_enabled("tenant_a")  # missing
    switch.write_text(content, encoding="utf-8")
    assert not OrgKillSwitch(switch, env=dict).is_ai_enabled("tenant_a")


# ------------------------------------------------------------------ TC-14-08
def test_tc_14_08_hot_reload_applies_to_the_next_ticket(tmp_path: Path) -> None:
    switch = tmp_path / "kill_switch.yaml"
    write_switch(switch, {})
    upstream = healthy()
    h = harness(tmp_path, [upstream], extra=1)
    h.runner.kill_switch = OrgKillSwitch(switch, env=dict)
    first = h.run("t_a")
    assert first.degraded_mode is None and first.llm_calls > 0
    calls = requests([upstream])
    write_switch(switch, {}, default=False)  # edited while the process runs
    second = h.run("t_b")
    assert second.degraded_mode == "kill_switch" and second.llm_calls == 0
    assert requests([upstream]) == calls  # 0 new LLM calls, no restart
    write_switch(switch, {AUTH.tenant_id: True}, default=False)
    assert h.run("t_x0").llm_calls > 0  # and back on


# ------------------------------------------------------------------ TC-14-10 (workflow_runs)
PRICING = PricingRegistry.from_mapping(
    {
        "pricing_version": "test-2026-12",
        "currency": "EUR",
        # placeholder rates for the test only (not real prices)
        "models": {"openai_compatible/model-eu": {"input_per_1m": "2", "output_per_1m": "8"}},
    }
)
COST_SQL = "SELECT estimated_cost_usd, currency, pricing_version FROM workflow_runs"


def test_tc_14_10_paid_model_cost_is_stored_in_workflow_runs(tmp_path: Path) -> None:
    h = harness(tmp_path, [healthy()], pricing=PRICING)
    out = h.run("t_a")
    row = h.rows(COST_SQL)[0]
    assert out.llm_calls > 0 and row["estimated_cost_usd"] > 0
    assert (row["currency"], row["pricing_version"]) == ("EUR", "test-2026-12")
    span = next(s for s in h.recorder.spans if s.name == "saf.llm")
    assert span.attributes["saf.currency"] == "EUR"
    assert span.attributes["saf.pricing_version"] == "test-2026-12"


def test_tc_14_10_partner_ollama_cost_is_null_without_errors(tmp_path: Path) -> None:
    local = healthy("ollama", local=True)
    h = harness(tmp_path, [local], pricing=PRICING)
    out = h.run("t_a")
    assert out.error_code is None and out.llm_calls > 0
    assert h.rows(COST_SQL)[0] == {
        "estimated_cost_usd": None,
        "currency": None,
        "pricing_version": None,
    }


# ------------------------------------------------------------------ TC-14-14
def test_tc_14_14_open_llm_breakers_leave_the_adapter_breaker_closed(tmp_path: Path) -> None:
    chain = [down("model-eu"), down("model-other")]
    egress = egress_adapter_breakers(clock=lambda: 0.0)
    h = harness(tmp_path, chain, extra=5)
    h.runner.egress_breakers = egress
    router = h.runner.llm
    assert isinstance(router, LLMRouter)
    for i in range(5):  # every LLM fails until both breakers are OPEN
        assert h.run(f"t_x{i}").error_code == "AI_UNAVAILABLE"
    assert all(router.breaker(u).state == CircuitState.OPEN for u in chain)
    out = h.run("t_b")  # reading tickets keeps working
    assert out.error_code == "AI_UNAVAILABLE" and out.outcome == "SUCCEEDED"
    assert egress.get(AUTH.tenant_id).state == CircuitState.CLOSED
    assert h.bundle("t_b").ticket_id == "t_b"
