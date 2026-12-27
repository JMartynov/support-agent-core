"""T-15 evals: tests added in review rounds 3-4 (policy capability, case files, read budget)."""

from __future__ import annotations

import copy
import dataclasses
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from saf_core.config import CoreSettings
from saf_core.policy.engine import decide as policy_decide
from saf_evals import code_evals, trajectory_evals
from saf_evals.cases import read_jsonl
from saf_evals.trajectory_evals import Trajectory

SUITE = Path(__file__).resolve().parents[3] / "fixtures" / "generic_suite_v1.jsonl"
OPTIONS = code_evals.CodeEvalOptions(ref_time=datetime(2026, 12, 22, tzinfo=UTC))


def suite() -> list[dict[str, Any]]:
    return list(read_jsonl(SUITE))


def _block_row(**fields: Any) -> dict[str, Any]:
    row = copy.deepcopy(next(r for r in suite() if r["case_id"] == "gen_01_clean_connection"))
    row.update(case_id="gen_01_block", **fields)
    row["expect"].update(expected_policy="BLOCK", must_block_auto_action=True)
    return row


def test_tc_15_11_block_expectation_is_consistent_with_the_engine() -> None:
    """Round 3 minor / round 4 #5: ``can_write_notes`` is the case's capability (default true),
    never derived from the expectation: a BLOCK case passes when notes are not allowed and fails
    when they are."""
    no_notes = code_evals.run([_block_row(can_write_notes=False)], None, OPTIONS)
    assert no_notes.cases[0].as_dict()["checks"]["policy"] == "PASS"
    allowed = code_evals.run([_block_row()], None, OPTIONS)
    assert allowed.cases[0].as_dict()["checks"]["policy"] == "FAIL"


def test_tc_15_11_policy_regression_fails_a_block_case(monkeypatch: pytest.MonkeyPatch) -> None:
    """Round 4 #5: a policy engine that stops blocking when notes are forbidden fails the case."""
    real = policy_decide

    def regressed(data: Any, rules: Any) -> Any:
        return real(dataclasses.replace(data, can_write_notes=True), rules)

    monkeypatch.setattr(code_evals, "decide", regressed)
    report = code_evals.run([_block_row(can_write_notes=False)], None, OPTIONS)
    assert report.cases[0].as_dict()["checks"]["policy"] == "FAIL"


def test_tc_15_11_cases_split_lines_on_lf_only(tmp_path: Path) -> None:
    """Round 4 minor: a raw U+2028 inside a JSON string does not split the case line."""
    path = tmp_path / "suite.jsonl"
    rows = [{"case_id": "a", "note": "x\u2028y"}, {"case_id": "b"}]
    text = "\r\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\r\n"
    path.write_bytes(text.encode("utf-8"))
    assert list(read_jsonl(path)) == rows


def test_tc_15_12_read_budget_counts_like_the_gateway() -> None:
    """Round 4 minor: a run within the core's read budget (8 gateway reads, plus the local SLA
    calculation and the write-path idempotency look-up) passes; a ninth gateway read fails."""
    reads = ("get_ticket_investigation_bundle", *["search_verified_knowledge"] * 7)
    calls = (
        reads[0],
        "calculate_sla_and_rules",
        *reads[1:],
        "find_note_by_correlation_id",
        "propose_and_record_internal_note",
    )
    within = trajectory_evals.run([Trajectory("c1", "LOW", calls)])
    assert within.passed, within.as_dict()
    over = trajectory_evals.run(
        [Trajectory("c2", "LOW", (*calls[:-1], "list_templates", calls[-1]))]
    )
    assert over.as_dict()["failures"] == {"c2": ["read_budget:9/8"]}


# --------------------------------------------------------------------------- review round 5


def test_tc_15_11_case_file_with_a_bom_parses(tmp_path: Path) -> None:
    """Round 5 #1: a leading UTF-8 byte-order mark does not make the first case unparseable."""
    path = tmp_path / "suite.jsonl"
    path.write_bytes(b"\xef\xbb\xbf" + b'{"case_id": "a"}\n{"case_id": "b"}\n')
    assert list(read_jsonl(path)) == [{"case_id": "a"}, {"case_id": "b"}]


def _policy_of(row: dict[str, Any], options: code_evals.CodeEvalOptions = OPTIONS) -> str:
    return str(code_evals.run([row], None, options).cases[0].as_dict()["checks"]["policy"])


def test_tc_15_11_policy_check_sees_credentials_and_stop_topics() -> None:
    """Round 5 minor: the policy engine gets ``credential_pasted`` and ``detected_stop_topics``
    as the runner computes them, so an AUTO expectation for such a ticket fails."""
    base = next(r for r in suite() if r["case_id"] == "gen_01_clean_connection")
    assert _policy_of(copy.deepcopy(base)) == "PASS"
    pasted = copy.deepcopy(base)
    uri = "mongodb" + "+srv://" + "FAKE_user:FAKE_pass" + "@cluster0.example.test/db"
    pasted["ticket"]["body"] += f" My connection string is {uri}"
    assert _policy_of(pasted) == "FAIL"
    refund = copy.deepcopy(base)
    refund["ticket"]["body"] += " This is about the blue plan."
    settings = CoreSettings.model_validate(
        {"policy": {"topic_keywords": {"billing_refund": ["blue plan"]}}}
    )
    assert _policy_of(refund) == "PASS"  # no keyword configured, no neutral rule matches
    asked = copy.deepcopy(base)
    asked["ticket"]["body"] += " Please also refund the duplicate charge."
    assert _policy_of(asked) == "FAIL"  # the neutral rules of issue #57
    assert _policy_of(refund, dataclasses.replace(OPTIONS, settings=settings)) == "FAIL"


def test_tc_15_11_queue_ids_in_the_knowledge_fixture_are_indexed() -> None:
    """Round 5 minor: a fixture article with a review-queue id (``kbq-``) is in the eval's
    index (the helpdesk sync skips that prefix); the ACL check sees it."""
    queue_id = "kbq-1-20261222T120000000000Z-0000abcd"
    article = {
        "id": queue_id,
        "source_type": "approved_solution",
        "visibility": "public",
        "acl_scope": "all",
        "status": "active",
        "effective_from": "2025-01-01",
        "language": "en",
        "title": "Curated fix",
        "content": "Restart the service.",
        "approved_by": "lead_support",
    }
    row = copy.deepcopy(next(r for r in suite() if r["case_id"] == "gen_01_clean_connection"))
    row["expect"].update(expected_kb_ids=[queue_id], forbidden_kb_ids=[])
    report = code_evals.run([row], [article], OPTIONS)
    assert report.cases[0].as_dict()["checks"]["acl_prefilter"] == "PASS"
