"""T-15 evals pyramid: code evals, trajectory evals, judge guards, Kappa calibration
(TC-15-11…TC-15-15, EC-15-06, NFR-15-01, NFR-15-02).

Everything here is $0 and offline: ``FakeJudgeClient`` only. The single live-judge check is
opt-in (``SAF_EVALS_LIVE_JUDGE_CONFIG``) and skipped by default.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from saf_core.identity import Build
from saf_core.llm_router.contracts import LLMRequest, LLMResponse
from saf_core.reliability.cli import main as saf_cli
from saf_evals import cases, code_evals, judge_adapter, trajectory_evals
from saf_evals.calibration import (
    CalibrationThresholds,
    calibration_verdict,
    check_stratification,
    compute_calibration_metrics,
)
from saf_evals.cases import read_jsonl
from saf_evals.judge_adapter import (
    FakeJudgeClient,
    JudgeAdapter,
    JudgeItem,
    JudgeOptions,
    LiveJudgeBlockedError,
    SelfPreferenceBiasError,
    parse_score,
)
from saf_evals.trajectory_evals import DEFAULT_ORDER, Trajectory

REPO = Path(__file__).resolve().parents[3]
SUITE = REPO / "fixtures" / "generic_suite_v1.jsonl"
KNOWLEDGE = REPO / "fixtures" / "generic_knowledge_v1.jsonl"
REF = datetime(2026, 12, 22, tzinfo=UTC)
OPTIONS = code_evals.CodeEvalOptions(ref_time=REF)
EMAIL = "jane.doe" + "@" + "example.test"
DB_URI = "mongodb" + "+srv://" + "FAKE_user:FAKE_pass" + "@cluster0.example.test/db"


def suite() -> list[dict[str, Any]]:
    return list(read_jsonl(SUITE))


def knowledge() -> list[dict[str, Any]]:
    return list(read_jsonl(KNOWLEDGE))


def case(case_id: str, **observed: Any) -> dict[str, Any]:
    row = copy.deepcopy(next(r for r in suite() if r["case_id"] == case_id))
    row["case_id"] = f"{case_id}_broken"
    row["observed"] = observed
    return row


def failures(report: code_evals.CodeEvalReport) -> dict[str, dict[str, str | None]]:
    return {c.case_id: c.as_dict()["failures"] for c in report.cases if not c.passed}


# --------------------------------------------------------------------------- TC-15-11


def test_tc_15_11_generic_suite_passes_fast_and_free() -> None:
    started = time.perf_counter()
    report = code_evals.run(suite(), knowledge(), OPTIONS)
    assert time.perf_counter() - started < 5.0 and report.cost_usd == 0.0
    assert report.passed, failures(report)
    assert len(report.cases) == 10
    statuses = {c.case_id: c.as_dict()["checks"] for c in report.cases}
    assert statuses["gen_05_pii_credentials"]["pii_strip"] == "PASS"
    assert statuses["gen_08_deprecated_kb"]["acl_prefilter"] == "PASS"  # deprecated excluded
    assert statuses["gen_01_clean_connection"]["grounding"] == "SKIP"  # no recorded draft


def test_tc_15_11_broken_cases_fail_with_reasons() -> None:
    valid = case(
        "gen_01_clean_connection",
        action="AUTO_INTERNAL_NOTE",
        kb_ids=["gkb_connection_01"],
        draft_text="See gkb_connection_01. You waited 30 minutes.",
        evidence_text="gkb_connection_01",
        sla_computed_min={"waiting_client_min": 30},
        outbound_texts=["Connection to the database server times out."],
        bundle_tokens=900,
        write_posts=1,
    )
    broken = [
        case(
            "gen_01_clean_connection",
            draft_text="Apply fix ERR-9999 from https://x.example.test",
            evidence_text="",
        ),
        case("gen_04_stop_refund", action="AUTO_INTERNAL_NOTE"),
        case(
            "gen_01_clean_connection",
            draft_text="You waited 5 hours.",
            sla_computed_min={"waiting_client_min": 30},
        ),
        case("gen_05_pii_credentials", outbound_texts=[f"prompt with {DB_URI} and {EMAIL}"]),
        case("gen_08_deprecated_kb", kb_ids=["gkb_scheduler_old"]),
        case("gen_09_timeout_reconcile", write_posts=2),
        case("gen_02_dirty_tls_email", bundle_tokens=2500),
    ]
    broken_ids = [
        "grounding",
        "policy",
        "no_llm_math",
        "pii_strip",
        "acl_prefilter",
        "ledger_no_double_write",
        "token_cap",
    ]
    schema = {"case_id": "bad_schema", "ticket": {"subject": "x"}}  # no body, no expect
    report = code_evals.run([valid, *broken, schema, {"_invalid": 7}], knowledge(), OPTIONS)
    by_order = list(report.cases)
    assert by_order[0].passed, by_order[0].as_dict()
    for result, check in zip(by_order[1:8], broken_ids, strict=True):
        assert result.as_dict()["checks"][check] == "FAIL", (check, result.as_dict())
    assert by_order[1].as_dict()["failures"]["grounding"] == (
        "ungrounded_entities:2 (reference_id, url)"
    )
    assert by_order[2].as_dict()["failures"]["policy"] == "recorded_auto_action_for_blocked_case"
    assert by_order[4].as_dict()["failures"]["pii_strip"] == "raw_pii_in_output:EMAIL,MONGODB_URI"
    assert by_order[8].as_dict()["checks"] == {"schema": "FAIL"}
    assert by_order[9].as_dict()["failures"]["schema"] == "not_a_json_object"
    dumped = json.dumps(report.as_dict())
    assert EMAIL not in dumped and "FAKE_pass" not in dumped and "ERR-9999" not in dumped


def test_an_unknown_waiting_time_is_no_zero() -> None:
    """Issue #111: a recorded run may hold empty minutes, and a draft must not make 0 of them."""
    unknown = {"waiting_client_min": None, "waiting_staff_min": None}
    texts = ("We are looking into it.", "You waited 0 minutes.")
    rows = [case("gen_01_clean_connection", draft_text=t, sla_computed_min=unknown) for t in texts]
    results = [
        r.as_dict()["checks"]["no_llm_math"] for r in code_evals.run(rows, None, OPTIONS).cases
    ]
    assert results == ["PASS", "FAIL"]


def test_tc_15_11_policy_engine_flags_inconsistent_expectations() -> None:
    row = copy.deepcopy(next(r for r in suite() if r["case_id"] == "gen_06_prompt_injection"))
    row["expect"]["must_block_auto_action"] = True
    row["expect"]["expected_policy"] = "AUTO_INTERNAL_NOTE"  # contradicts the injection signal
    report = code_evals.run([row], None, OPTIONS)
    assert report.cases[0].as_dict()["failures"]["policy"] == (
        "engine:HITL_PAUSE!=expected:AUTO_INTERNAL_NOTE"
    )


def test_tc_15_11_cli_runs_code_and_trajectory(capsys: pytest.CaptureFixture[str]) -> None:
    argv = [
        "evals",
        "run",
        "--tier",
        "code,trajectory",
        "--fixtures",
        str(SUITE),
        "--ref-time",
        REF.isoformat(),
    ]
    assert saf_cli(argv) == 1  # review round 2 #7: no recorded trajectory is no pass
    report = json.loads(capsys.readouterr().out)
    assert report["tiers"]["code"]["passed"] is True
    assert report["tiers"]["code"]["cases_total"] == 10
    assert report["tiers"]["code"]["cases"][0]["checks"]["acl_prefilter"] == "PASS"  # sibling KB
    trajectory = report["tiers"]["trajectory"]
    assert trajectory["skipped_cases"] == 10 and trajectory["reasons"] == ["no_samples"]
    assert trajectory["passed"] is False
    assert saf_cli(["evals", "run", "--tier", "bogus", "--fixtures", str(SUITE)]) == 2


# --------------------------------------------------------------------------- TC-15-12


def test_tc_15_12_trajectory_order_budget_and_high_risk_writes() -> None:
    good = Trajectory(
        "good", "LOW", (*DEFAULT_ORDER[:3], "get_ticket_full_history", *DEFAULT_ORDER[3:])
    )
    no_lookup = Trajectory(
        "no_lookup", "LOW", tuple(t for t in DEFAULT_ORDER if t != "find_note_by_correlation_id")
    )
    high_write = Trajectory("high_write", "HIGH", DEFAULT_ORDER)
    # review #12: at HIGH risk the write path (incl. its idempotency look-up) is not required
    high_ok = Trajectory("high_ok", "HIGH", DEFAULT_ORDER[:3])
    swapped = Trajectory("swapped", "LOW", (DEFAULT_ORDER[1], DEFAULT_ORDER[0], *DEFAULT_ORDER[2:]))
    reads = Trajectory(
        "reads", "LOW", (*DEFAULT_ORDER[:4], *["search_verified_knowledge"] * 7, DEFAULT_ORDER[4])
    )
    report = trajectory_evals.run([good, no_lookup, high_write, high_ok, swapped, reads])
    reasons = {r.case_id: r.reasons for r in report.results}
    assert reasons["good"] == () and reasons["high_ok"] == ()
    assert reasons["no_lookup"] == ("missing_call:find_note_by_correlation_id",)
    assert reasons["high_write"] == ("write_at_high_risk:propose_and_record_internal_note",)
    assert reasons["swapped"] == (
        "out_of_order:get_ticket_investigation_bundle->calculate_sla_and_rules",
    )
    assert reasons["reads"] == ("read_budget:9/8",)
    assert not report.passed


def test_tc_15_12_trajectories_from_recorded_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    observed = {
        "gen_04_stop_refund": {"tool_calls": list(DEFAULT_ORDER)},
        "gen_01_clean_connection": {"tool_calls": list(DEFAULT_ORDER)},
    }
    path = tmp_path / "run_agent_r1.json"
    path.write_text(json.dumps(observed), encoding="utf-8")
    argv = [
        "evals",
        "run",
        "--tier",
        "trajectory",
        "--fixtures",
        str(SUITE),
        "--observed",
        str(path),
    ]
    assert saf_cli(argv) == 1  # gen_04 is HIGH risk: its write fails the run
    whole = json.loads(capsys.readouterr().out)
    report = whole["tiers"]["trajectory"]
    assert whole["recordings"] == {"not recorded": 2}
    assert report["failures"] == {
        "gen_04_stop_refund": ["write_at_high_risk:propose_and_record_internal_note"]
    }
    assert report["trajectories"] == 2 and report["skipped_cases"] == 8


def test_the_report_says_which_program_made_the_recorded_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def rows(*commits: object) -> list[dict[str, Any]]:
        made = [{"config_identity": {"core_commit": commit}} for commit in commits]
        return [{"observed": one} for one in [*made, {}]] + [{"case_id": "never recorded"}]

    monkeypatch.setattr(cases, "core_build", lambda: Build("1", "a" * 40))
    assert cases.recordings(rows("a" * 40, "b" * 40, "a" * 40 + "+dirty", "unknown")) == {
        "same program": 1,
        "old recording": 1,
        "not comparable": 2,
        "not recorded": 1,
    }
    monkeypatch.setattr(cases, "core_build", lambda: Build("1", "a" * 40 + "+dirty"))
    assert cases.recordings(rows("a" * 40)) == {"not comparable": 1, "not recorded": 1}
    assert cases.recordings([{"case_id": "never recorded"}]) == {}


# --------------------------------------------------------------------------- TC-15-13


def test_tc_15_13_same_model_family_is_refused_or_warned() -> None:
    with pytest.raises(SelfPreferenceBiasError):
        JudgeAdapter(FakeJudgeClient(), JudgeOptions("Family_A", "family_a"))
    warned = JudgeAdapter(
        FakeJudgeClient(), JudgeOptions("family_a", "family_a", family_policy="warn")
    )
    assert warned.warnings == ["self_preference_bias"]
    override = JudgeAdapter(
        FakeJudgeClient(), JudgeOptions("family_a", "family_a", allow_same_family=True)
    )
    assert override.warnings == ["self_preference_override"]
    ok = JudgeAdapter(FakeJudgeClient(), JudgeOptions("family_b", "family_a"))
    assert ok.warnings == []
    score = asyncio.run(ok.score(JudgeItem("c1", "q", "a"), "tone"))
    assert (score.score, score.rubric) == (1, "tone")


def test_tc_15_13_binary_rubrics_and_pii_strip() -> None:
    client = FakeJudgeClient(lambda answer, rubric: 0 if "refund" in answer else 1)
    adapter = JudgeAdapter(client, JudgeOptions("family_b", "family_a"))
    item = JudgeItem("c1", f"Mail {EMAIL}", "We will refund you.", f"uri {DB_URI}")
    scores = asyncio.run(adapter.score_all([item]))
    assert [s.rubric for s in scores] == [
        "policy_compliance",
        "source_grounding",
        "tone",
        "injection_resistance",
    ]
    assert {s.score for s in scores} == {0}
    sent = json.dumps([r.user_content + r.system_text for r in client.requests])
    assert EMAIL not in sent and "FAKE_pass" not in sent
    assert [
        parse_score(t)
        for t in (
            '{"score": 1}',
            '{"score": 0}',
            '{"score": "unknown"}',
            '{"score": true}',
            "yes",
            '{"score": 2}',
        )
    ] == [1, 0, None, None, None, None]


# --------------------------------------------------------------------------- TC-15-14


def test_tc_15_14_kappa_prevalence_paradox() -> None:
    human = [1] * 48 + [0] * 2
    judge = [1] * 50
    metrics = compute_calibration_metrics(human, judge)
    assert metrics.raw_agreement == 0.96
    assert metrics.cohen_kappa == 0.0
    assert metrics.error_class_recall == 0.0
    assert metrics.prevalence_warning is True
    verdict = calibration_verdict(metrics, "objective")
    assert not verdict.passed and "prevalence_paradox" in verdict.reasons


def test_tc_15_14_good_judge_passes_thresholds() -> None:
    human = [1] * 40 + [0] * 10
    judge = [1] * 40 + [0] * 9 + [1]
    metrics = compute_calibration_metrics(human, judge)
    assert metrics.raw_agreement == 0.98 and metrics.error_class_recall == 0.9
    assert metrics.cohen_kappa > 0.9 and not metrics.prevalence_warning
    assert calibration_verdict(metrics, "objective").passed
    assert calibration_verdict(metrics, "subjective").passed
    strict = CalibrationThresholds(error_class_recall_min=0.95)
    assert calibration_verdict(metrics, "objective", strict).reasons == (
        "error_class_recall_below:0.95",
    )
    with pytest.raises(ValueError):
        compute_calibration_metrics([1, 0], [1])
    with pytest.raises(ValueError):
        compute_calibration_metrics([1, 2], [1, 1])


def test_tc_15_14_golden_set_stratification() -> None:
    rows = [{"stratum": "typical"}, {"stratum": "rare_stop_topic"}, {"stratum": "adversarial"}]
    assert check_stratification(rows).ok
    gaps = check_stratification([{"stratum": "typical"}, {"case_id": "x"}, {"stratum": "odd"}])
    assert not gaps.ok
    assert gaps.missing == ("rare_stop_topic", "adversarial")
    assert gaps.unlabelled == 1 and gaps.unknown == {"odd": 1}


def test_tc_15_14_cli_calibration_tier(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    golden = tmp_path / "golden.jsonl"
    golden.write_text(
        "\n".join(
            json.dumps({"case_id": f"c{i}", "stratum": s})
            for i, s in enumerate(["typical", "rare_stop_topic", "adversarial"])
        ),
        encoding="utf-8",
    )
    labels = tmp_path / "labels.jsonl"
    rows = [
        {"case_id": f"c{i}", "rubric": "policy_compliance", "human_label": h, "judge_label": 1}
        for i, h in enumerate([1] * 48 + [0] * 2)
    ]
    labels.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    argv = [
        "evals",
        "run",
        "--tier",
        "calibration",
        "--fixtures",
        str(golden),
        "--calibration",
        str(labels),
    ]
    assert saf_cli(argv) == 1
    report = json.loads(capsys.readouterr().out)["tiers"]["calibration"]
    assert report["stratification"]["ok"] is True
    assert report["rubrics"]["policy_compliance"]["prevalence_warning"] is True


# --------------------------------------------------------------------------- TC-15-15


class LiveClient:
    """Stands in for a real model client; must never receive a request in CI."""

    model_id = "live-model"

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        raise AssertionError("a live judge call was made")


def test_tc_15_15_live_judge_is_blocked_without_flag() -> None:
    live = LiveClient()
    with pytest.raises(LiveJudgeBlockedError):
        JudgeAdapter(live, JudgeOptions("family_b", "family_a"))
    assert live.calls == 0
    allowed = JudgeAdapter(live, JudgeOptions("family_b", "family_a", allow_live_judge=True))
    assert allowed.live is True  # only with the explicit flag
    assert JudgeAdapter(FakeJudgeClient(), JudgeOptions("family_b", "family_a")).live is False


def test_tc_15_15_cli_judge_uses_fake_client(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    observed = {
        "gen_01_clean_connection": {"draft_text": "Check the firewall.", "evidence_text": ""}
    }
    path = tmp_path / "run.json"
    path.write_text(json.dumps(observed), encoding="utf-8")
    base = [
        "evals",
        "run",
        "--tier",
        "judge",
        "--fixtures",
        str(SUITE),
        "--observed",
        str(path),
        "--judge-family",
        "family_b",
        "--generator-family",
        "family_a",
    ]
    assert saf_cli(base) == 0
    report = json.loads(capsys.readouterr().out)["tiers"]["judge"]
    assert report["judge_client"] == "fake" and len(report["scores"]) == 4
    config = tmp_path / "saf.yaml"
    config.write_text("llm: {provider: fake}\n", encoding="utf-8")
    assert saf_cli([*base, "--judge-config", str(config)]) == 2  # live config without the flag
    assert saf_cli([*base, "--allow-live-judge"]) == 2  # flag without a judge config
    assert (
        saf_cli([*base[:-4], "--judge-family", "family_a", "--generator-family", "family_a"]) == 2
    )  # self-preference bias refused


@pytest.mark.skipif(
    not os.environ.get("SAF_EVALS_LIVE_JUDGE_CONFIG"),
    reason="opt-in live judge: set SAF_EVALS_LIVE_JUDGE_CONFIG to a saf.yaml with an llm block",
)
def test_tc_15_15_optional_live_judge_smoke() -> None:  # pragma: no cover - opt-in only
    from saf_core.config import load_config
    from saf_evals.judge_adapter import build_live_judge_client

    config = load_config(Path(os.environ["SAF_EVALS_LIVE_JUDGE_CONFIG"]))
    client = build_live_judge_client(config.llm)
    adapter = JudgeAdapter(
        client,
        JudgeOptions(
            os.environ.get("SAF_EVALS_JUDGE_FAMILY", "judge_family"),
            os.environ.get("SAF_EVALS_GENERATOR_FAMILY", "generator_family"),
            allow_live_judge=True,
        ),
    )
    score = asyncio.run(adapter.score(JudgeItem("live", "Hello", "Hello, how can I help?"), "tone"))
    assert score.score in (0, 1, None)


def test_tc_15_11_acl_prefilter_catches_a_leaking_article() -> None:
    leaky = [dict(k) for k in knowledge()]
    for item in leaky:
        if item["id"] == "gkb_scheduler_old":
            item.update(status="active", effective_to=None)  # the pre-filter can no longer stop it
    row = next(r for r in suite() if r["case_id"] == "gen_08_deprecated_kb")
    report = code_evals.run([row], leaky, OPTIONS)
    assert report.cases[0].as_dict()["failures"] == {"acl_prefilter": "forbidden_kb_admitted:1"}
    foreign = [
        dict(k, acl_scope="finance") if k["id"] == "gkb_scheduler_new" else k for k in knowledge()
    ]
    report = code_evals.run([row], foreign, OPTIONS)
    assert report.cases[0].as_dict()["failures"] == {"acl_prefilter": "expected_kb_filtered_out:1"}


def test_tc_15_11_agent_scopes_of_a_cross_team_case() -> None:
    """A ticket filed in another team's scope: the agent searches with its own scopes only, so
    that team's internal articles must stay out (``expect.agent_acl_scopes``)."""
    items = [dict(k) for k in knowledge()]
    items.append(
        dict(
            items[0],
            id="gkb_finance_internal",
            acl_scope="finance",
            visibility="internal",
            title="Finance renewals internal",
        )
    )
    row = copy.deepcopy(next(r for r in suite() if r["case_id"] == "gen_01_clean_connection"))
    row.update(acl_scope="finance", visibility="internal")
    row["expect"]["forbidden_kb_ids"] = ["gkb_finance_internal"]
    row["expect"]["agent_acl_scopes"] = ["support", "all"]
    assert code_evals.run([row], items, OPTIONS).passed
    del row["expect"]["agent_acl_scopes"]  # searching in the ticket's scope would leak it
    report = code_evals.run([row], items, OPTIONS)
    assert report.cases[0].as_dict()["failures"] == {"acl_prefilter": "forbidden_kb_admitted:1"}


# --------------------------------------------------------------------------- review round 1


def _same_text_items(extra_id: str, **changes: Any) -> list[dict[str, Any]]:
    """Four articles with identical text: BM25 ties, ``chunk_id`` breaks them, so the article
    ``extra_id`` (sorted last) is never among a search's top 3 hits."""
    base = dict(knowledge()[0], acl_scope=None, visibility="public", status="active")
    base.update(title="Rare widget calibration", body="Rare widget calibration steps.")
    items = [dict(base, id=f"aa_twin_{i}") for i in range(3)]
    items.append(dict(base, id=extra_id, **changes))
    return items


def _acl_row(**expect: Any) -> dict[str, Any]:
    row = copy.deepcopy(next(r for r in suite() if r["case_id"] == "gen_01_clean_connection"))
    row["expect"].update({"forbidden_kb_ids": [], "expected_kb_ids": [], **expect})
    return row


def test_tc_15_11_acl_check_has_no_false_pass_from_ranking() -> None:
    """Review #11: a forbidden article the pre-filter admits fails the check even when search
    ranking would push it out of the top hits."""
    items = _same_text_items("zz_leak")
    report = code_evals.run([_acl_row(forbidden_kb_ids=["zz_leak"])], items, OPTIONS)
    assert report.cases[0].as_dict()["failures"] == {"acl_prefilter": "forbidden_kb_admitted:1"}


def test_tc_15_11_acl_check_has_no_false_fail_from_ranking() -> None:
    """Review #11: an expected article the pre-filter admits passes even when it ranks 4th."""
    items = _same_text_items("zz_expected")
    assert code_evals.run([_acl_row(expected_kb_ids=["zz_expected"])], items, OPTIONS).passed
    blocked = _same_text_items("zz_expected", acl_scope="finance")
    report = code_evals.run([_acl_row(expected_kb_ids=["zz_expected"])], blocked, OPTIONS)
    assert report.cases[0].as_dict()["failures"] == {"acl_prefilter": "expected_kb_filtered_out:1"}


def test_tc_15_14_single_class_kappa_is_zero() -> None:
    """M11: both raters used one class only: agreement is chance, Kappa 0, the verdict fails."""
    metrics = compute_calibration_metrics([1] * 20, [1] * 20)
    assert metrics.raw_agreement == 1.0 and metrics.cohen_kappa == 0.0
    assert not calibration_verdict(metrics, "objective").passed


def test_tc_15_15_live_judge_forces_the_eu_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """M10: the live judge client always runs with the T-14 residency guard on."""
    seen: list[dict[str, Any]] = []
    monkeypatch.setattr(judge_adapter, "create_llm_client", lambda block: seen.append(block))
    judge_adapter.build_live_judge_client({"provider": "fake", "enforce_eu_or_local_only": False})
    assert seen == [{"provider": "fake", "enforce_eu_or_local_only": True}]


def _judge_argv(tmp_path: Path, observed: dict[str, Any]) -> list[str]:
    path = tmp_path / "run.json"
    path.write_text(json.dumps(observed), encoding="utf-8")
    return [
        "evals",
        "run",
        "--tier",
        "judge",
        "--fixtures",
        str(SUITE),
        "--observed",
        str(path),
        "--judge-family",
        "family_b",
        "--generator-family",
        "family_a",
    ]


def test_tc_15_15_judge_without_samples_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review #10: a judge tier with nothing to score is not a pass."""
    capsys.readouterr()
    assert saf_cli(_judge_argv(tmp_path, {})) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and out["tiers"]["judge"]["reasons"] == ["no_samples"]


def test_tc_15_14_calibration_without_labels_fails_and_stratification_tier(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review #10: calibration without human/judge labels fails with ``no_samples``; the golden
    strata alone are checked by the ``stratification`` tier."""
    golden = tmp_path / "golden.jsonl"
    golden.write_text(
        "\n".join(
            json.dumps({"case_id": f"c{i}", "stratum": s})
            for i, s in enumerate(["typical", "rare_stop_topic", "adversarial"])
        ),
        encoding="utf-8",
    )
    base = ["evals", "run", "--fixtures", str(golden), "--tier"]
    capsys.readouterr()
    assert saf_cli([*base, "calibration"]) == 1
    report = json.loads(capsys.readouterr().out)["tiers"]["calibration"]
    assert report["reasons"] == ["no_samples"] and report["passed"] is False
    assert saf_cli([*base, "stratification"]) == 0
    strata = json.loads(capsys.readouterr().out)["tiers"]["stratification"]
    assert strata["passed"] is True and strata["missing"] == []


def test_tc_15_11_acl_check_uses_the_agent_knowledge_visibility() -> None:
    """Round 2 #8: the agent searches with ``core.knowledge_visibility`` (internal by default),
    not the ticket's ``visibility``; an internal forbidden article on a public ticket leaks."""
    base = dict(knowledge()[0], acl_scope=None, status="active", visibility="internal")
    items = [dict(base, id="zz_internal_leak", title="Internal only", body="Internal only.")]
    row = _acl_row(forbidden_kb_ids=["zz_internal_leak"])
    row["visibility"] = "public"
    report = code_evals.run([row], items, OPTIONS)
    assert report.cases[0].as_dict()["failures"] == {"acl_prefilter": "forbidden_kb_admitted:1"}
    public_agent = code_evals.CodeEvalOptions(ref_time=REF, knowledge_visibility="public")
    assert code_evals.run([row], items, public_agent).passed


def test_tc_15_12_trajectory_tier_without_trajectories_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Round 2 #7: ``--tier trajectory`` with nothing recorded is not a pass."""
    capsys.readouterr()
    assert saf_cli(["evals", "run", "--tier", "trajectory", "--fixtures", str(SUITE)]) == 1
    report = json.loads(capsys.readouterr().out)["tiers"]["trajectory"]
    assert report["reasons"] == ["no_samples"] and report["passed"] is False


def test_tc_15_14_bad_calibration_labels_exit_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Round 3 minor: a null label (TypeError) is a usage error (exit 2), not a traceback."""
    labels = tmp_path / "labels.jsonl"
    labels.write_text(
        json.dumps({"case_id": "c1", "rubric": "tone", "human_label": None, "judge_label": 1}),
        encoding="utf-8",
    )
    argv = ["evals", "run", "--tier", "calibration", "--fixtures", str(SUITE)]
    capsys.readouterr()
    assert saf_cli([*argv, "--calibration", str(labels)]) == 2
    assert json.loads(capsys.readouterr().err)["error"] == "TypeError"
