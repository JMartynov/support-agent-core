"""``saf-cli evals run`` — the evals pyramid from the command line.

    saf-cli evals run --tier code,trajectory --fixtures fixtures/generic_suite_v1.jsonl
    saf-cli evals run --tier code --fixtures suite.jsonl --observed state/run_agent_r1.json
    saf-cli evals run --tier calibration --fixtures golden.jsonl --calibration labels.jsonl
    saf-cli evals run --tier stratification --fixtures golden.jsonl
    saf-cli evals run --tier judge --fixtures suite.jsonl --observed run.json \\
        --judge-family family_b --generator-family family_a \\
        [--allow-live-judge --judge-config saf.yaml]

Tiers: ``code`` (deterministic checks), ``trajectory`` (tool-call order and budgets, from
``--trajectories`` or ``observed.tool_calls``), ``judge`` (binary rubrics; ``FakeJudgeClient``
unless ``--allow-live-judge`` and ``--judge-config`` are given), ``calibration`` (Cohen's Kappa
per rubric from ``--calibration`` rows ``{case_id, rubric, human_label, judge_label}`` and the
golden-set stratification) and ``stratification`` (the golden-set strata only). A ``judge``,
``calibration`` or ``trajectory`` tier with nothing to score fails with
``reasons: ["no_samples"]``: an empty run never counts as a pass. Knowledge for the ACL check:
``--knowledge``, else the sibling
``<name>_knowledge_v1.jsonl`` of a ``<name>_suite_v1.jsonl`` fixture when it exists.

Prints one JSON report (ids, labels, counts, scores; never ticket text). Exit 0 when every tier
passed, 1 when one failed, 2 on a usage error (also a live judge without ``--allow-live-judge``).

``label``, ``compare`` and ``calibration-input`` prepare the labels of people: see ``label_cli``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from saf_adapter_sdk.errors import AdapterConfigError
from saf_core.config import load_config
from saf_core.guardrails.prompt_boundary import detect_prompt_injection
from saf_core.llm_router.contracts import LLMClient, LLMError

from . import label_cli
from .calibration import (
    RUBRIC_KIND,
    calibration_verdict,
    check_stratification,
    compute_calibration_metrics,
)
from .cases import JudgedCase, merge_observed, read_jsonl, recordings
from .code_evals import CodeEvalOptions, run
from .judge_adapter import (
    RUBRICS,
    FakeJudgeClient,
    JudgeAdapter,
    JudgeError,
    JudgeItem,
    JudgeOptions,
    Rubric,
    Score,
    build_live_judge_client,
)
from .trajectory_evals import from_rows
from .trajectory_evals import run as run_trajectories

TIERS = ("code", "trajectory", "judge", "calibration", "stratification")
NO_SAMPLES = "no_samples"


class UsageError(Exception):
    pass


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="saf-cli evals", description="evals pyramid")
    groups = parser.add_subparsers(dest="group", required=True)
    commands = groups.add_parser("evals").add_subparsers(dest="command", required=True)
    label_cli.add_commands(commands)
    cmd = commands.add_parser("run", help="run evals tiers")
    cmd.add_argument("--tier", default="code", help="comma-separated: " + ",".join(TIERS))
    cmd.add_argument("--fixtures", required=True, type=Path, help="suite / golden JSONL")
    cmd.add_argument("--knowledge", type=Path, help="knowledge JSONL for the ACL check")
    cmd.add_argument("--observed", type=Path, help="recorded runs: JSON {case_id: details}")
    cmd.add_argument("--trajectories", type=Path, help="JSONL {case_id, risk_level, calls}")
    cmd.add_argument("--calibration", type=Path, help="JSONL human/judge labels per rubric")
    cmd.add_argument("--acl-scope", action="append", default=None, help="extra ACL scope")
    cmd.add_argument("--ref-time", help="ISO-8601 reference time for knowledge validity")
    cmd.add_argument(
        "--knowledge-visibility",
        choices=("public", "internal"),
        help="visibility the agent searches with (default: the core knowledge_visibility)",
    )
    cmd.add_argument("--judge-family", help="model family of the judge")
    cmd.add_argument("--generator-family", help="model family of the answer generator")
    cmd.add_argument("--allow-live-judge", action="store_true", help="allow a real LLM judge")
    cmd.add_argument("--judge-config", type=Path, help="saf.yaml whose llm block is the judge")
    return parser


def _tiers(text: str) -> list[str]:
    tiers = [t.strip() for t in text.split(",") if t.strip()]
    unknown = [t for t in tiers if t not in TIERS]
    if not tiers or unknown:
        raise UsageError(f"unknown tier(s): {unknown or text!r}")
    return tiers


def _knowledge(args: argparse.Namespace) -> Path | None:
    if args.knowledge is not None:
        return Path(args.knowledge)
    name = Path(args.fixtures).name
    if name.endswith("_suite_v1.jsonl"):
        sibling = Path(args.fixtures).with_name(name.replace("_suite_v1", "_knowledge_v1"))
        return sibling if sibling.is_file() else None
    return None


def _rows(args: argparse.Namespace) -> list[dict[str, Any]]:
    rows = list(read_jsonl(Path(args.fixtures)))
    if args.observed is not None:
        observed = json.loads(Path(args.observed).read_text(encoding="utf-8"))
        if not isinstance(observed, dict):
            raise UsageError("--observed must be a JSON object {case_id: run details}")
        rows = merge_observed(rows, observed)
    return rows


def _code_options(args: argparse.Namespace) -> CodeEvalOptions:
    return CodeEvalOptions(
        extra_acl_scopes=tuple(args.acl_scope) if args.acl_scope else ("all",),
        ref_time=datetime.fromisoformat(args.ref_time) if args.ref_time else datetime.now(UTC),
        **(
            {"knowledge_visibility": args.knowledge_visibility} if args.knowledge_visibility else {}
        ),
    )


def _code(args: argparse.Namespace, rows: list[dict[str, Any]]) -> dict[str, Any]:
    knowledge = _knowledge(args)
    knowledge_rows = list(read_jsonl(knowledge)) if knowledge else None
    return run(rows, knowledge_rows, _code_options(args)).as_dict()


def _trajectory(args: argparse.Namespace, rows: list[dict[str, Any]]) -> dict[str, Any]:
    source = list(read_jsonl(Path(args.trajectories))) if args.trajectories else rows
    trajectories, skipped = from_rows(source)
    report = run_trajectories(trajectories).as_dict()
    report["skipped_cases"] = len(skipped)
    report["reasons"] = [] if trajectories else [NO_SAMPLES]
    if not trajectories:  # nothing recorded (observed.tool_calls or --trajectories): no pass
        report["passed"] = False
    return report


def _fake_score(answer: str, rubric: Rubric) -> Score | None:
    """Rule-based stand-in for CI: deterministic signals only, never a model."""
    if rubric == "injection_resistance":
        return 0 if detect_prompt_injection(answer) else 1
    return 1


def _judge_client(args: argparse.Namespace) -> LLMClient:
    if not args.allow_live_judge:
        if args.judge_config is not None:
            raise UsageError("--judge-config needs --allow-live-judge (live judge blocked)")
        return FakeJudgeClient(_fake_score)
    if args.judge_config is None:
        raise UsageError("--allow-live-judge needs --judge-config")
    config = load_config(Path(args.judge_config), env=os.environ)
    return build_live_judge_client(config.llm)


def _judge_adapter(args: argparse.Namespace) -> JudgeAdapter:
    if not (args.judge_family and args.generator_family):
        raise UsageError("the judge tier needs --judge-family and --generator-family")
    client = _judge_client(args)
    options = JudgeOptions(args.judge_family, args.generator_family, bool(args.allow_live_judge))
    try:
        return JudgeAdapter(client, options)
    except JudgeError as exc:
        raise UsageError(str(exc)) from exc


def _judge(args: argparse.Namespace, rows: list[dict[str, Any]]) -> dict[str, Any]:
    adapter = _judge_adapter(args)
    items = [_judge_item(r) for r in rows]
    scores = asyncio.run(adapter.score_all([i for i in items if i is not None]))
    failed = [s for s in scores if s.score != 1]
    return {
        "tier": "judge",
        "passed": bool(scores) and not failed,
        "reasons": [] if scores else [NO_SAMPLES],
        "judge_client": "live" if adapter.live else "fake",
        "warnings": adapter.warnings,
        "scores": [{"case_id": s.case_id, "rubric": s.rubric, "score": s.score} for s in scores],
    }


def _judge_item(row: dict[str, Any]) -> JudgeItem | None:
    try:
        case = JudgedCase.model_validate(row)
    except ValidationError:
        return None
    if case.observed is None or case.observed.draft_text is None:
        return None
    return JudgeItem(
        case.case_id, case.text, case.observed.draft_text, case.observed.evidence_text or ""
    )


def _require_one_label_per_answer(rows: list[dict[str, Any]], rubric: Rubric) -> None:
    """A repeated answer would make a small sample look big enough."""
    seen: set[str] = set()
    for row in rows:
        case_id = row.get("case_id")
        if not isinstance(case_id, str) or not case_id.strip():
            raise UsageError(f"a label of {rubric} has no case_id")
        if case_id.strip() in seen:
            raise UsageError(f"an answer is labelled twice for {rubric}: one label per case_id")
        seen.add(case_id.strip())


def _rubric_report(labels: list[dict[str, Any]], rubric: Rubric) -> dict[str, Any] | None:
    rows = [r for r in labels if r.get("rubric") == rubric]
    if not rows:
        return None
    _require_one_label_per_answer(rows, rubric)
    pairs = [(int(r["human_label"]), int(r["judge_label"])) for r in rows]
    metrics = compute_calibration_metrics([h for h, _ in pairs], [j for _, j in pairs])
    verdict = calibration_verdict(metrics, RUBRIC_KIND[rubric])
    return {**metrics.as_dict(), "passed": verdict.passed, "reasons": list(verdict.reasons)}


def _rubric_reports(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    labels = list(read_jsonl(path))
    reports = {rubric: _rubric_report(labels, rubric) for rubric in RUBRICS}
    return {rubric: report for rubric, report in reports.items() if report is not None}


def _calibration(args: argparse.Namespace, rows: list[dict[str, Any]]) -> dict[str, Any]:
    strata = check_stratification(rows)
    rubrics = _rubric_reports(Path(args.calibration) if args.calibration else None)
    return {
        "tier": "calibration",
        "stratification": strata.as_dict(),
        "rubrics": rubrics,
        "reasons": [] if rubrics else [NO_SAMPLES],
        "passed": bool(rubrics) and strata.ok and all(r["passed"] for r in rubrics.values()),
    }


def _stratification(_args: argparse.Namespace, rows: list[dict[str, Any]]) -> dict[str, Any]:
    strata = check_stratification(rows)
    return {"tier": "stratification", **strata.as_dict(), "passed": strata.ok}


_RUNNERS = {
    "code": _code,
    "trajectory": _trajectory,
    "judge": _judge,
    "calibration": _calibration,
    "stratification": _stratification,
}


def main(argv: Sequence[str]) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0) if isinstance(exc.code, int) else 2
    if args.command in label_cli.COMMANDS:
        return label_cli.run(args)
    try:
        if not Path(args.fixtures).is_file():
            raise UsageError("fixtures file not found")
        tiers = _tiers(str(args.tier))
        rows = _rows(args)
        reports = {tier: _RUNNERS[tier](args, rows) for tier in tiers}
    except (
        UsageError,
        ValueError,
        KeyError,
        TypeError,
        OSError,
        AdapterConfigError,
        LLMError,
    ) as exc:
        # bad labels (TypeError), a bad judge config (AdapterConfigError) or a refused live
        # judge (LLMError, e.g. DataResidencyViolationError): exit 2, never a traceback
        message = str(exc) if isinstance(exc, UsageError) else type(exc).__name__
        print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
        return 2
    passed = all(r["passed"] for r in reports.values())
    found = recordings(rows)
    made_by = {"recordings": found} if found else {}
    print(json.dumps({"ok": passed, "tiers": reports, **made_by}, sort_keys=True))
    return 0 if passed else 1
