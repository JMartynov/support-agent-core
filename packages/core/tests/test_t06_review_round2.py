"""Regression tests (one section per finding)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from core_testkit import (
    AUTH,
    REF,
    Harness,
    as_json,
    rule_based,
    run_sync,
    scripted,
    ticket,
)
from saf_adapter_sdk import AdapterError, WriteResult
from saf_core.config import SafConfig, load_core_settings
from saf_core.gateway.gateway import (
    NoteRequest,
    SessionScope,
    ToolGateway,
    ToolNotAllowedError,
    WriteOutcomeUnknownError,
)
from saf_core.guardrails.normalize import normalize
from saf_core.guardrails.sla_math import DEFAULT_FIELD_PATTERNS, SlaRules, missing_fields
from saf_core.reliability import LedgerStatus, StepKey

CASE = ticket("t_one", "SRV lookup fails", "querySrv ENOTFOUND when connecting.")
OTHER = ticket("t_other", "Private matter", "Text of another customer.")


def _investigate(*calls: object) -> Any:
    return scripted({"investigate": [as_json({"tool_calls": list(calls)})]})


# 1 + 2 --------------------------------------------- malformed or refused model tool calls
@pytest.mark.parametrize(
    "call",
    [
        {"tool": "list_templates", "args": ["x"]},
        {"tool": "list_templates", "args": "x"},
        {"tool": "list_templates", "args": 3},
        {"tool": "search_verified_knowledge", "args": {"tool": "x", "query": "y"}},
        {"tool": "search_verified_knowledge", "args": {"query": {"nested": 1}}},
        {"tool": "get_ticket_bundle", "args": {"ticket_id": "t_other"}},
        {"tool": "add_internal_note", "args": {}},
        {"tool": "list_templates", "args": {"page": 2}},
        "not an object",
    ],
)
def test_bad_model_tool_call_pauses_with_a_warning_note(tmp_path: Path, call: object) -> None:
    h = Harness(tmp_path, [CASE, OTHER], llm=_investigate(call))
    out = h.run("t_one")  # no exception, the batch can go on
    assert out.outcome == "SUCCEEDED"
    assert out.decision is not None and out.decision.action == "HITL_PAUSE"
    assert "model_tool_call_refused" in out.decision.reasons
    notes = h.notes("t_one")
    assert len(notes) == 1 and "model_tool_call_refused" in notes[0]
    assert not h.notes("t_other")


def test_valid_model_tool_call_is_served(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CASE], llm=_investigate({"tool": "list_templates", "args": {}}))
    out = h.run("t_one")
    assert out.decision is not None and "model_tool_call_refused" not in out.decision.reasons


# 3 ---------------------------------------------------- visibility only from the session
def test_model_cannot_choose_internal_visibility(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CASE])
    gw = ToolGateway(h.adapter, h.runner.knowledge, SessionScope(AUTH, "t_one", REF))
    with pytest.raises(ToolNotAllowedError):
        run_sync(gw.read("search_verified_knowledge", {"query": "x", "visibility": "internal"}))
    hits = run_sync(gw.read("search_verified_knowledge", {"query": "report memory"}))
    assert "kb_agg_oom_01" not in [h.kb_id for h in hits]  # session default: public only
    internal = SessionScope(AUTH, "t_one", REF, knowledge_visibility="internal")
    gw2 = ToolGateway(h.adapter, h.runner.knowledge, internal)
    hits2 = run_sync(gw2.read("search_verified_knowledge", {"query": "report memory"}))
    assert "kb_agg_oom_01" in [h.kb_id for h in hits2]


# 4 ---------------------------------------------------- failing reconcile lookup = AMBIGUOUS
def test_reconcile_lookup_error_is_ambiguous(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CASE], llm=rule_based(), faults=["write_timeout_after_commit"])
    find, write = h.adapter.find_note_by_correlation_id, h.adapter.add_internal_note
    posted = {"yes": False}

    async def tracked_write(*args: Any) -> Any:
        try:
            return await write(*args)
        finally:
            posted["yes"] = True

    async def flaky(ticket_id: str, correlation_id: str) -> Any:
        if posted["yes"]:  # only the reconciliation lookup fails
            raise AdapterError("lookup failed")
        return await find(ticket_id, correlation_id)

    h.adapter.add_internal_note = tracked_write  # type: ignore[method-assign,assignment]
    h.adapter.find_note_by_correlation_id = flaky  # type: ignore[method-assign]
    out = h.run("t_one")
    assert (out.outcome, out.error_code) == ("AMBIGUOUS", WriteOutcomeUnknownError.code)
    assert h.rows("SELECT status FROM execution_ledger")[0]["status"] == "AMBIGUOUS"


# 5 ---------------------------------------------------- the note write ignores the read clock
def test_note_write_after_a_slow_investigation_is_allowed(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CASE])
    ticks = iter([0.0, 500.0, 500.0, 500.0])
    gw = ToolGateway(
        h.adapter, h.runner.knowledge, SessionScope(AUTH, "t_one", REF, clock=lambda: next(ticks))
    )

    def note(number: int) -> NoteRequest:
        key = StepKey(AUTH.tenant_id, f"k{number}")
        return NoteRequest(key, "0" * 64, "t_one", "Escalation note.", f"saf-cid-{number}", None)

    first = run_sync(gw.write_note_with_ledger(note(1), h.runner.ledger, 60))
    assert first.status == LedgerStatus.SUCCEEDED and h.adapter.post_calls == 1
    with pytest.raises(Exception, match="note writes"):
        run_sync(gw.write_note_with_ledger(note(2), h.runner.ledger, 60))
    assert h.adapter.post_calls == 1


# 6 ---------------------------------------------------- unconfirmed write results
@pytest.mark.parametrize("update", [{"ok": False}, {"dry_run": True}])
def test_unconfirmed_write_is_not_succeeded(tmp_path: Path, update: dict[str, bool]) -> None:
    h = Harness(tmp_path, [CASE], llm=rule_based())

    async def fake_write(ticket_id: str, body: str, cid: str, version: str | None) -> WriteResult:
        base = {"ok": True, "ticket_id": ticket_id, "correlation_id": cid, "note_id": "n1"}
        return WriteResult.model_validate({**base, **update})

    h.adapter.add_internal_note = fake_write  # type: ignore[method-assign,assignment]
    out = h.run("t_one")
    assert out.outcome == "FAILED" and out.error_code == "WRITE_NOT_CONFIRMED"
    assert h.rows("SELECT status FROM execution_ledger")[0]["status"] == "FAILED"


# 7 ---------------------------------------------------- no raw ungrounded values in notes
def test_ungrounded_values_never_reach_the_note(tmp_path: Path) -> None:
    url = "https://attacker.example.test/collect"
    bad = as_json({"kind": "draft", "text": f"Download the fix from {url}", "cited_kb_ids": []})
    h = Harness(tmp_path, [CASE], llm=scripted({"draft": [bad, bad]}))
    out = h.run("t_one")
    assert out.decision is not None and "ungrounded_entities" in out.decision.reasons
    note = h.notes("t_one")[0]
    assert url not in note and "attacker" not in note and "Draft reply" not in note
    assert "Ungrounded entities: 1 (url)" in note


# 8 ---------------------------------------------------- policy files merge recursively
def test_policy_files_merge_recursively(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(
        "topics: {alpha: {risk: LOW}}\nmandatory_fields: {alpha: [os]}\n", encoding="utf-8"
    )
    (tmp_path / "b.yaml").write_text(
        "topics: {beta: {risk: MEDIUM}}\ntopic_keywords: {beta: ['beta']}\n", encoding="utf-8"
    )
    config = SafConfig(core={"policy_files": ["a.yaml", "b.yaml"]}, base_dir=tmp_path)
    policy = load_core_settings(config).policy
    assert set(policy.topics) == {"alpha", "beta"}
    assert policy.mandatory_fields == {"alpha": ["os"]} and "beta" in policy.topic_keywords


# 9 ---------------------------------------------------- error ids are case-sensitive
def test_error_id_and_code_ignore_ordinary_words() -> None:
    rules = SlaRules(
        mandatory_fields={"t": ("error_id", "error_code")},
        field_patterns=dict(DEFAULT_FIELD_PATTERNS),
    )
    assert missing_fields("utf-8 on win-10, see some_word", "t", rules) == [
        "error_id",
        "error_code",
    ]
    assert missing_fields("got AGG-OOM-7781 and LIC_TIMEOUT", "t", rules) == []


# 10 --------------------------------------------------- disclaimers never blank real text
def test_disclaimer_phrase_inside_a_sentence_keeps_the_text() -> None:
    text = "Our registered office cannot connect: querySrv ENOTFOUND.\nPlease help."
    assert normalize(text) == text


def test_disclaimer_block_is_dropped_but_later_text_is_kept() -> None:
    text = (
        "Export hangs at 0%.\n\n"
        "This e-mail and any attachments are confidential.\nDo not forward.\n\n"
        "PS: it also fails on Linux."
    )
    assert normalize(text) == "Export hangs at 0%.\nPS: it also fails on Linux."
