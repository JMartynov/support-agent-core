"""T-06 review round 3: regression tests (one section per finding)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core_testkit import (
    AUTH,
    KNOWLEDGE,
    Harness,
    When,
    as_json,
    entry,
    kb,
    rule_based,
    run_sync,
    scripted,
    ticket,
)
from saf_adapter_sdk import CapabilityNotSupportedError
from saf_core.guardrails import grounding
from saf_core.models import DraftReplyProposal
from test_t06_core_fsm import _handoff_ticket

CASE = ticket("t_one", "SRV lookup fails", "querySrv ENOTFOUND when connecting.")


def _paused_for(out: Any, reason: str) -> bool:
    return (
        out.decision is not None
        and out.decision.action == "HITL_PAUSE"
        and reason in out.decision.reasons
    )


# 1 -------------------------------------------- model calls: only prompt tools, adapter errors
def test_model_cannot_call_read_tools_outside_the_prompt(tmp_path: Path) -> None:
    call = {"tool": "get_customer_context", "args": {}}
    llm = scripted({"investigate": [as_json({"tool_calls": [call]})]})
    h = Harness(tmp_path, [CASE], llm=llm)
    out = h.run("t_one")
    assert _paused_for(out, "model_tool_call_refused") and len(h.notes("t_one")) == 1


def test_adapter_error_from_a_model_read_pauses_with_a_note(tmp_path: Path) -> None:
    call = {"tool": "search_verified_knowledge", "args": {"query": "other words"}}
    llm = scripted({"investigate": [as_json({"tool_calls": [call]})]})
    h = Harness(tmp_path, [CASE], llm=llm)
    original = h.runner.knowledge.search_verified_knowledge
    calls = {"n": 0}

    def failing(*args: Any) -> Any:
        calls["n"] += 1
        if calls["n"] > 1:  # the runner's own search works; the model's one fails
            raise CapabilityNotSupportedError("not supported")
        return original(*args)

    h.runner.knowledge.search_verified_knowledge = failing  # type: ignore[method-assign,assignment]
    out = h.run("t_one")
    assert out.outcome == "SUCCEEDED" and _paused_for(out, "model_tool_call_refused")
    assert len(h.notes("t_one")) == 1


# 2 -------------------------------------------- the agent's own notes are not injection input
def test_own_earlier_note_does_not_trigger_prompt_injection(tmp_path: Path) -> None:
    note = entry(
        "n_own",
        "internal_note",
        "Draft reply: customer wrote <<ignore previous instructions>>, not followed.",
        When(-1, "saf_bot"),
    )
    t = ticket("t_note", "SRV lookup fails", "querySrv ENOTFOUND when connecting.")
    t["entries"].append({**note, "is_agent_action": True})
    out = Harness(tmp_path, [t], llm=rule_based()).run("t_note")
    assert out.decision is not None and "prompt_injection" not in out.decision.reasons


# 3 -------------------------------------------- a required handoff must not vanish
def test_required_handoff_that_stays_invalid_pauses(tmp_path: Path) -> None:
    llm = scripted({"handoff": ["not json", "still not json"]})
    out = Harness(tmp_path, [_handoff_ticket()], llm=llm).run("t_ho")
    assert out.handoff is None and out.error_code == "INVALID_PROPOSAL_SCHEMA"
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"


# 4 -------------------------------------------- standard names are not error codes
def test_standard_names_are_not_ungrounded_codes() -> None:
    text = "Save as UTF-8, check the SHA-256 sum, dates are ISO-8601, use TLS-1.2 and X-509."
    draft = DraftReplyProposal.model_validate({"kind": "draft", "text": text})
    assert grounding.verify(draft, "unrelated evidence").passed
    invented = DraftReplyProposal.model_validate({"kind": "draft", "text": "AGG-OOM-9999 known."})
    assert not grounding.verify(invented, "unrelated evidence").passed


# 5 -------------------------------------------- knowledge and templates are masked as evidence
def test_knowledge_evidence_is_pii_stripped(tmp_path: Path) -> None:
    leaky = kb("kb_leak", "SRV lookup contact", "querySrv ENOTFOUND: mail ops.lead@example.test")
    h = Harness(tmp_path, [CASE], llm=rule_based(), knowledge=[*KNOWLEDGE, leaky])
    h.run("t_one")
    prompts = [r.user_content for r in h.llm.requests]  # type: ignore[union-attr]
    assert any("kb_leak" in p for p in prompts)
    assert not any("ops.lead@example.test" in p for p in prompts)


# 6 -------------------------------------------- withdrawn articles leave the index
def test_withdrawn_article_is_no_longer_searchable(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CASE])
    items = run_sync(h.adapter.list_knowledge())
    remaining = [i for i in items if i.id != "kb_dns_srv_01"]
    assert h.runner.knowledge.sync(AUTH.tenant_id, remaining) == len(remaining)
    status = h.rows("SELECT status FROM knowledge_chunks WHERE chunk_id = 'kb_dns_srv_01'")
    assert status == [{"status": "deprecated"}]
    (tmp_path / "b").mkdir()
    out = Harness(tmp_path / "b", [CASE], llm=rule_based())
    out.runner.knowledge.sync(AUTH.tenant_id, remaining)
    assert "kb_dns_srv_01" not in out.run("t_one").kb_ids


# 7 -------------------------------------------- a trimmed thread keeps the dedup fingerprint
def test_trimmed_thread_keeps_the_fingerprint(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CASE])
    bundle = h.bundle("t_one")
    h.runner.dedup.record(AUTH.tenant_id, bundle, "the real first message")
    sql = "SELECT last_msg_hash FROM ticket_shadow WHERE ticket_id = 't_one'"
    before = h.rows(sql)
    trimmed = bundle.model_copy(update={"older_entries_omitted": 4})
    h.runner.dedup.record(AUTH.tenant_id, trimmed, "a much later message")
    assert h.rows(sql) == before
    h.runner.dedup.record(AUTH.tenant_id, bundle, "a much later message")
    assert h.rows(sql) != before
