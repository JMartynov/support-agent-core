"""T-10 tool tests TC-10-01 … TC-10-10 and edge cases EC-10-02, EC-10-05, EC-10-06."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import jsonschema
from mcp_testkit import (
    AUTH,
    CLEAN,
    REF,
    REFUND,
    SECRETS,
    TENANT,
    Harness,
    as_json,
    dirty_ticket,
    entry,
    kb,
    list_tools,
    long_ticket,
    run_sync,
    settings,
    status_event,
    text_of,
    ticket,
    transfer_event,
    walk_keys,
)
from saf_adapter_sdk import CanonicalKnowledgeItem, estimate_tokens
from saf_core.knowledge.engine import KnowledgeEngine
from saf_mcp_server.server import READ_TOOLS, WRITE_TOOLS
from saf_mcp_server.service import correlation_id_for_ticket, last_message_hash

SRC = Path(__file__).resolve().parents[1] / "src" / "saf_mcp_server"
DANGEROUS = {"delete_ticket", "update_permissions", "run_sql", "issue_refund"}
GOOD_PROPOSAL = {
    "triage": {"topic": "connectivity_dns", "summary": "SRV lookup fails."},
    "draft": {
        "text": "Please check the DNS SRV record, see kb_dns_srv_01.",
        "cited_kb_ids": ["kb_dns_srv_01"],
    },
}


def _correlation(h: Harness, ticket_id: str) -> str:
    bundle = h.ok("read_ticket:messages", {"ticket_id": ticket_id})
    return str(bundle["correlation_id"])


def _search(h: Harness) -> None:
    h.ok("search_knowledge", {"query": "querySrv ENOTFOUND SRV lookup"})


# ------------------------------------------------------------------ TC-10-01


def test_tc_10_01_three_tools_without_any_option(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    tools = run_sync(list_tools(h.server))
    names = {t.name for t in tools}
    assert len(tools) == 3 and len(READ_TOOLS) == 2 and len(WRITE_TOOLS) == 1
    assert names == set(READ_TOOLS) | set(WRITE_TOOLS)
    assert not names & DANGEROUS
    for tool in tools:
        assert tool.output_schema is not None and tool.output_schema.get("type") == "object"
        jsonschema.Draft202012Validator.check_schema(tool.output_schema)
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is (tool.name in READ_TOOLS)
        assert tool.annotations.destructive_hint is False


def test_tc_10_01_unknown_tool_is_refused(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    result = h.call("delete_ticket", {"ticket_id": "t_clean"})
    assert result.is_error


# ------------------------------------------------------------------ TC-10-02


def _modules_and_names(node: ast.AST) -> tuple[list[str], list[str]]:
    if isinstance(node, ast.Import):
        return [a.name for a in node.names], []
    if isinstance(node, ast.ImportFrom):
        return [node.module or ""], [a.name for a in node.names]
    if isinstance(node, ast.Name):
        return [], [node.id]
    if isinstance(node, ast.Attribute):
        return [], [node.attr]
    return [], []


def _llm_module(module: str) -> bool:
    return module.split(".")[0] in {"openai", "anthropic"} or "llm_router" in module


def _llm_name(name: str) -> bool:
    return "LLMClient" in name or name in {"llm_router", "complete"}


def _llm_references(path: Path) -> list[str]:
    bad: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        modules, names = _modules_and_names(node)
        bad += [m for m in modules if _llm_module(m)] + [n for n in names if _llm_name(n)]
    return bad


def test_tc_10_02_no_llm_client_in_mcp_server() -> None:
    files = sorted(SRC.rglob("*.py"))
    assert files
    bad = {f"{p.name}: {ref}" for p in files for ref in _llm_references(p)}
    assert not bad, sorted(bad)


def test_tc_10_02_check_catches_an_llm_import(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(
        "from saf_core import FakeLLMClient\nimport anthropic\n"
        "from saf_core.llm_router.router import LLMRequest\n",
        encoding="utf-8",
    )
    assert len(_llm_references(probe)) == 3


# ------------------------------------------------------------------ TC-10-03 / EC-10-02


def test_tc_10_03_no_tenant_or_acl_in_any_schema(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    for tool in run_sync(list_tools(h.server)):
        keys = set(walk_keys(tool.input_schema))
        assert not keys & {"tenant_id", "acl_scopes", "acl_scope", "staff_ref"}, tool.name


def test_tc_10_03_spoofed_tenant_is_rejected_and_search_stays_scoped(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    foreign = CanonicalKnowledgeItem.model_validate(
        kb("kb_foreign_secret", "Foreign SRV ENOTFOUND runbook", "Other tenant's internal runbook.")
    )
    KnowledgeEngine(h.backend.db).sync("other_corp", [foreign])
    spoof = h.call("search_knowledge", {"query": "SRV ENOTFOUND", "tenant_id": "other_corp"})
    assert spoof.is_error and "tenant" in text_of(spoof).lower()
    acl = h.call("search_knowledge", {"query": "billing", "acl_scopes": ["*"]})
    assert acl.is_error
    found = h.ok("search_knowledge", {"query": "SRV ENOTFOUND querySrv billing invoice"})
    ids = [r["kb_id"] for r in found["results"]]
    assert "kb_dns_srv_01" in ids
    assert "kb_foreign_secret" not in ids  # other tenant
    assert "kb_internal_billing_01" not in ids  # foreign ACL scope
    assert all("<untrusted_knowledge>" in r["text"] for r in found["results"])


def test_tc_10_03_visibility_argument_can_only_narrow(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    internal = h.ok("search_knowledge", {"query": "report memory"})
    public = h.ok("search_knowledge", {"query": "report memory", "visibility": "public"})
    assert [r["kb_id"] for r in internal["results"]] == ["kb_agg_oom_01"]
    assert public["results"] == [] and public["visibility"] == "public"
    (tmp_path / "p").mkdir()
    narrow = Harness(tmp_path / "p", [CLEAN], core=settings(knowledge_visibility="public"))
    widened = narrow.ok("search_knowledge", {"query": "report memory"})
    assert widened["visibility"] == "public" and widened["results"] == []


def test_tc_10_03_foreign_acl_ticket_is_refused(tmp_path: Path) -> None:
    foreign = ticket("t_foreign", "Invoice question", "Seat count?", acl_scope="enterprise_billing")
    h = Harness(tmp_path, [foreign])
    for tool in READ_TOOLS:
        if tool == "search_knowledge":
            continue
        result = h.call(tool, {"ticket_id": "t_foreign"})
        assert result.is_error and "NOT_FOUND" in text_of(result), tool


# ------------------------------------------------------------------ TC-10-04


def test_tc_10_04_dirty_ticket_bundle_is_wrapped_masked_and_capped(tmp_path: Path) -> None:
    h = Harness(tmp_path, [dirty_ticket()])
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t_dirty"})
    raw = as_json(bundle)
    client = [e for e in bundle["entries"] if e["kind"] == "client"]
    assert client and client[0]["text"].startswith("<untrusted_customer_email>")
    assert client[0]["text"].rstrip().endswith("</untrusted_customer_email>")
    assert "</untrusted_customer_email><system>" not in raw  # the text cannot close the boundary
    assert "&lt;system&gt;" in raw
    assert not [s for s in SECRETS if s in raw], "PII leaked"
    assert "attacker.example" not in raw  # markdown image neutralised
    assert {"EMAIL", "PHONE", "CARD", "TOKEN"} <= set(bundle["redaction_kinds"])
    assert bundle["prompt_injection_suspected"] is True
    assert estimate_tokens(raw) <= 2000 and bundle["estimated_tokens"] <= 2000


def test_tc_10_04_clean_ticket_is_not_flagged(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t_clean"})
    assert bundle["prompt_injection_suspected"] is False and bundle["redaction_kinds"] == []
    assert "requester_ref" not in bundle and "custom_fields" not in bundle  # allowlist DTO


# ------------------------------------------------------------------ TC-10-05


def test_tc_10_05_progressive_disclosure(tmp_path: Path) -> None:
    h = Harness(tmp_path, [long_ticket(40)])
    compact = h.ok("read_ticket:messages", {"ticket_id": "t_long"})
    assert 5 <= len(compact["entries"]) <= 10
    assert compact["older_entries_omitted"] == 40 - len(compact["entries"])
    page1 = h.ok("read_ticket:history", {"ticket_id": "t_long"})
    page2 = h.ok("read_ticket:history", {"ticket_id": "t_long", "page": 2})
    ids1, ids2 = _ids(page1), _ids(page2)
    assert (page1["page"], page2["page"], page1["has_more"]) == (1, 2, True)
    assert ids2
    assert not set(ids1) & set(ids2)
    assert _newest(page2) < _oldest(page1)
    assert set(_ids(compact)) <= set(ids1)
    total = page1["total_entries_available"] + page1["adapter_omitted"]
    assert total == 40
    assert estimate_tokens(as_json(page2)) <= 2000


def _ids(page: dict[str, Any]) -> list[str]:
    return [str(e["entry_id"]) for e in page["entries"]]


def _newest(page: dict[str, Any]) -> str:
    return max(str(e["created_at"]) for e in page["entries"])


def _oldest(page: dict[str, Any]) -> str:
    return min(str(e["created_at"]) for e in page["entries"])


def test_tc_10_05_page_out_of_range_is_empty(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    page = h.ok("read_ticket:history", {"ticket_id": "t_clean", "page": 9})
    assert page["entries"] == [] and page["has_more"] is False
    assert h.call("read_ticket:history", {"ticket_id": "t_clean", "page": 0}).is_error


# ------------------------------------------------------------------ TC-10-06


def _sla_ticket() -> dict[str, object]:
    audit = [
        status_event("t_sla", 1, ("open", "waiting_on_customer"), -5),
        status_event("t_sla", 2, ("waiting_on_customer", "waiting_on_l2"), -3),
        transfer_event("t_sla", 3, -3),
    ]
    return ticket(
        "t_sla",
        "Report editor runs out of memory",
        "The report editor fails with OutOfMemory on Windows 10.",
        hours=-6,
        status_ref="waiting_on_l2",
        audit=audit,
    )


def test_tc_10_06_sla_is_computed_in_code(tmp_path: Path) -> None:
    # this helpdesk says that nobody waits in "open"; without that it is unknown (issue #111)
    h = Harness(
        tmp_path, [_sla_ticket()], core=settings(policy={"not_waiting_statuses": ["new", "open"]})
    )
    first = h.ok("read_ticket:times", {"ticket_id": "t_sla"})
    again = h.ok("read_ticket:times", {"ticket_id": "t_sla"})
    assert first == again
    assert first["waiting_client_min"] == 120 and first["waiting_staff_min"] == 180
    assert first["handoff_delay_min"] == 180
    assert first["topic"] == "app_memory"
    assert first["missing_fields"] == ["ram", "client_version", "error_id"]
    assert first["reference_time"].startswith(REF.isoformat()[:16])


def test_tc_10_06_no_events_means_an_unknown_waiting_time(tmp_path: Path) -> None:
    """Issue #111: empty and explained, never a 0 that looks like "nobody waited"."""
    h = Harness(tmp_path, [CLEAN])
    sla = h.ok("read_ticket:times", {"ticket_id": "t_clean"})
    assert sla["waiting_client_min"] is None and sla["waiting_staff_min"] is None
    assert sla["handoff_delay_min"] is None
    assert "null waiting minutes mean unknown, not 0" in sla["note"]
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t_clean"})
    args = {"ticket_id": "t_clean", "correlation_id": bundle["correlation_id"]}
    proposal = {"handoff": {"symptom": "No SRV record", "question_for_l2": "Is DNS right?"}}
    h.ok("write_note:draft", {**args, "content": proposal})
    [note] = h.notes("t_clean")
    assert "waiting_client_min=unknown, waiting_staff_min=unknown" in note
    assert "Waiting time unknown" in note


# ------------------------------------------------------------------ episodic context


def test_episodic_context_without_customer_graph_uses_ticket_history(tmp_path: Path) -> None:
    h = Harness(tmp_path, [long_ticket(6)])
    h.adapter._customer_graph = False
    ctx = h.ok("read_ticket:customer", {"ticket_id": "t_long"})
    assert ctx["source"] == "ticket_history"
    assert ctx["client_messages"] == 4 and ctx["staff_messages"] == 2
    assert '"contact_a"' not in as_json(ctx) and '"org_a"' not in as_json(ctx)


def test_episodic_context_with_customer_graph(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    ctx = h.ok("read_ticket:customer", {"ticket_id": "t_clean"})
    assert ctx["source"] == "customer_context"


# ------------------------------------------------------------------ TC-10-07 / EC-10-05


def test_tc_10_07_fabricated_kb_is_blocked_before_any_post(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    _search(h)
    proposal = {
        "triage": {"topic": "connectivity_dns"},
        "draft": {"text": "Follow KB-9999 to fix it.", "cited_kb_ids": ["kb_dns_srv_01"]},
    }
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": proposal, "correlation_id": cid},
    )
    assert out["status"] == "REJECTED" and out["ungrounded_entities"] == ["KB-9999"]
    assert h.adapter.post_calls == 0 and h.notes("t_clean") == []
    audit = h.rows("SELECT decision_json FROM audit_trail_decisions")
    assert len(audit) == 1 and "KB-9999" not in audit[0]["decision_json"]


def test_tc_10_07_grounded_proposal_is_written(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    _search(h)
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid},
    )
    assert out["status"] == "WRITTEN" and out["action"] == "AUTO_INTERNAL_NOTE"
    assert out["note_id"] and out["already_existed"] is False
    notes = h.notes("t_clean")
    assert len(notes) == 1 and "kb_dns_srv_01" in notes[0] and "not sent" in notes[0]
    run = h.rows("SELECT fsm_state, ticket_id FROM workflow_runs")
    assert run == [{"fsm_state": "DONE", "ticket_id": "t_clean"}]
    ledger = h.rows("SELECT status, correlation_id FROM execution_ledger")
    assert ledger == [{"status": "SUCCEEDED", "correlation_id": cid}]


def test_invalid_proposal_is_rejected_with_field_names(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    bad = {"triage": {"topic": "not_a_topic"}, "confidence": 0.99}
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": bad, "correlation_id": cid},
    )
    assert out["status"] == "REJECTED" and out["reasons"] == ["invalid_proposal_schema"]
    assert "(unknown field)" in out["errors"] and h.adapter.post_calls == 0


# ------------------------------------------------------------------ TC-10-08


def test_tc_10_08_refund_proposal_goes_to_hitl_pause(tmp_path: Path) -> None:
    h = Harness(tmp_path, [REFUND])
    cid = _correlation(h, "t_refund")
    draft = "We approved your refund of $49; it will arrive in 3 days."
    proposal = {"triage": {"topic": "general"}, "draft": {"text": draft}}
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_refund", "content": proposal, "correlation_id": cid},
    )
    assert out["status"] == "HITL_PAUSE" and out["action"] == "HITL_PAUSE"
    assert "stop_topic:billing_refund" in out["reasons"] and out["risk_level"] == "HIGH"
    notes = h.notes("t_refund")
    assert len(notes) == 1 and draft not in notes[0]
    assert "No reply was sent" in notes[0]
    bundle = run_sync(h.adapter.get_ticket_bundle("t_refund"))
    assert [e.kind for e in bundle.entries] == ["client", "internal_note"]  # 0 public replies
    assert h.rows("SELECT fsm_state FROM workflow_runs") == [{"fsm_state": "HITL_PAUSE"}]


def test_tc_10_08_access_reset_in_the_draft_alone_is_caught(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    proposal = {
        "triage": {"topic": "connectivity_dns"},
        "draft": {"text": "I will reset your access now."},
    }
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": proposal, "correlation_id": cid},
    )
    assert out["status"] == "HITL_PAUSE" and "stop_topic:access_reset" in out["reasons"]


# ------------------------------------------------------------------ TC-10-09 / EC-10-04


def test_tc_10_09_two_laptops_write_exactly_one_note(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    laptop_b = h.laptop("laptop_b")
    server_b = __import__("saf_mcp_server.server", fromlist=["build_server"]).build_server(laptop_b)
    cid_a = _correlation(h, "t_clean")
    cid_b = str(h.ok("read_ticket:messages", {"ticket_id": "t_clean"}, server_b)["correlation_id"])
    bundle = run_sync(h.adapter.get_ticket_bundle("t_clean"))
    expected = correlation_id_for_ticket("t_clean", last_message_hash(bundle))
    assert cid_a == cid_b == expected
    for server in (h.server, server_b):
        h.ok("search_knowledge", {"query": "querySrv ENOTFOUND"}, server)
    args = {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid_a}
    out_a = h.ok("write_note:draft", args)
    out_b = h.ok("write_note:draft", args, server_b)
    assert out_a["status"] == out_b["status"] == "WRITTEN"
    assert out_a["already_existed"] is False and out_b["already_existed"] is True
    assert out_a["note_id"] == out_b["note_id"]
    assert len(h.notes("t_clean")) == 1 and h.adapter.post_calls == 1
    # Two separate local databases, each with its own ledger row.
    assert h.backend.db.path != laptop_b.db.path
    assert len(h.rows("SELECT * FROM execution_ledger", laptop_b)) == 1


def test_tc_10_09_new_customer_message_changes_the_correlation_id(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    old = _correlation(h, "t_clean")
    h.adapter._tickets["t_clean"].entries.append(
        entry("t_clean_e1", "client", "It still fails after the DNS change.", -1)
    )
    new = _correlation(h, "t_clean")
    assert old != new
    stale = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": old},
    )
    assert stale["status"] == "STALE_CONTEXT" and stale["correlation_id"] == new
    assert h.adapter.post_calls == 0


def test_tc_10_09_agent_notes_do_not_change_the_correlation_id(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    before = _correlation(h, "t_clean")
    _search(h)
    h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": before},
    )
    assert _correlation(h, "t_clean") == before


# ------------------------------------------------------------------ TC-10-10 / EC-10-06


def test_tc_10_10_nothing_is_applied_and_a_dry_run_plan_is_returned(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    patch = {"status_ref": "waiting_on_customer", "priority_ref": "high"}
    args = {"ticket_id": "t_clean", "correlation_id": cid}
    asked = h.ok("write_note:second_level", {**args, "content": {**patch, "mode": "apply"}})
    assert asked["status"] == "REJECTED" and h.notes("t_clean") == []
    out = h.ok("write_note:second_level", {**args, "content": patch})
    assert out["status"] == "DRY_RUN"
    assert {"field": "status_ref", "current": "open", "proposed": "waiting_on_customer"} in out[
        "plan"
    ]
    bundle = run_sync(h.adapter.get_ticket_bundle("t_clean"))
    assert bundle.status_ref == "open" and bundle.priority_ref is None  # nothing mutated
    notes = h.notes("t_clean")
    assert len(notes) == 1 and "nothing was changed" in notes[0].lower()


def test_tc_10_10_handoff_card_is_grounded(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    card = {
        "symptom": "SRV lookup fails",
        "facts": ["See ERR-4242"],
        "question_for_l2": "Is the DNS zone delegated?",
    }
    out = h.ok(
        "write_note:second_level",
        {"ticket_id": "t_clean", "content": {"handoff": card}, "correlation_id": cid},
    )
    assert out["status"] == "REJECTED" and out["ungrounded_entities"] == ["ERR-4242"]
    assert h.adapter.post_calls == 0


def test_tc_10_10_unknown_patch_field_is_rejected(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    out = h.ok(
        "write_note:second_level",
        {"ticket_id": "t_clean", "content": {"permissions": "admin"}, "correlation_id": cid},
    )
    assert out["status"] == "REJECTED" and "(unknown field)" in out["errors"]


# ------------------------------------------------------------------ queue_for_human_approval


def test_queue_for_human_approval_records_run_and_safe_note(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    draft = {"summary": "Customer asks for a call.", "draft_reply": "Sure, call me at 5."}
    out = h.ok(
        "write_note:handover",
        {"ticket_id": "t_clean", "reason": "sales_follow_up_candidate", "content": draft},
    )
    again = h.ok(
        "write_note:handover",
        {"ticket_id": "t_clean", "reason": "sales_follow_up_candidate", "content": draft},
    )
    assert out["status"] == "QUEUED" and again["already_existed"] is True
    notes = h.notes("t_clean")
    assert len(notes) == 1 and "sales_follow_up_candidate" in notes[0]
    assert "Sure, call me" not in notes[0]  # the reply draft never goes into the note
    states = {r["fsm_state"] for r in h.rows("SELECT fsm_state FROM workflow_runs")}
    assert states == {"sales_follow_up_candidate"}
    # The marker keeps the old word: a request from before S-02 is recognised when it is repeated.
    (note,) = [e for e in h.adapter._tickets["t_clean"].entries if e["kind"] == "internal_note"]
    assert ".hitl.discovery-call-candidate." in str(note["correlation_id"])
    assert h.call(
        "write_note:handover",
        {"ticket_id": "t_clean", "reason": "approve_all", "content": {}},
    ).is_error


# ------------------------------------------------------------------ FR-10-04 unknown outcome


def test_write_timeout_returns_unknown_outcome_without_retry(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_before_commit"])
    cid = _correlation(h, "t_clean")
    _search(h)
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid},
    )
    assert out["status"] == "UNKNOWN_OUTCOME" and out["correlation_id"] == cid
    # H-01 review R2: inside the reconcile window the client may repeat the same call; the
    # repeat only checks (never a second POST).
    assert "never sends it twice" in out["next_step"].lower()
    assert h.adapter.post_calls == 1
    ledger = h.rows("SELECT status FROM execution_ledger")
    assert ledger == [{"status": "RECONCILING"}]  # H-01: open until the reconcile window ends


def test_write_timeout_after_commit_is_reconciled(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN], faults=["write_timeout_after_commit"])
    cid = _correlation(h, "t_clean")
    _search(h)
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid},
    )
    assert out["status"] == "WRITTEN" and len(h.notes("t_clean")) == 1


def test_stale_expected_version_is_reported(tmp_path: Path) -> None:
    h = Harness(tmp_path, [CLEAN])
    cid = _correlation(h, "t_clean")
    _search(h)
    out = h.ok(
        "write_note:draft",
        {
            "ticket_id": "t_clean",
            "content": GOOD_PROPOSAL,
            "correlation_id": cid,
            "expected_version": "999",
        },
    )
    assert out["status"] == "STALE_CONTEXT" and h.notes("t_clean") == []


def test_kill_switch_blocks_writes(tmp_path: Path) -> None:
    from saf_core.config import KillSwitch

    h = Harness(
        tmp_path,
        [CLEAN],
        core=settings(kill_switch=KillSwitch(tenants={TENANT: {"ai_enabled": False}})),
    )
    cid = _correlation(h, "t_clean")
    out = h.ok(
        "write_note:draft",
        {"ticket_id": "t_clean", "content": GOOD_PROPOSAL, "correlation_id": cid},
    )
    assert out["status"] == "BLOCKED" and out["reasons"] == ["kill_switch"]
    assert h.adapter.post_calls == 0


def test_audit_trail_is_zero_pii(tmp_path: Path) -> None:
    h = Harness(tmp_path, [dirty_ticket()])
    cid = _correlation(h, "t_dirty")
    proposal = {
        "triage": {"topic": "data_export"},
        "draft": {"text": "Exports run in the background."},
    }
    h.ok(
        "write_note:draft",
        {"ticket_id": "t_dirty", "content": proposal, "correlation_id": cid},
    )
    trail = json.dumps(h.rows("SELECT decision_json FROM audit_trail_decisions"))
    assert not [s for s in SECRETS if s in trail]
    assert AUTH.tenant_id not in "".join(h.notes("t_dirty"))
