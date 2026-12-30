"""Calibration of the judge: both kinds of mistakes, and a sample that can show them."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from saf_core.reliability.cli import main as saf_cli
from saf_evals.calibration import (
    CalibrationMetrics,
    calibration_verdict,
    compute_calibration_metrics,
)

GOOD, BAD = [1] * 40, [0] * 10
SAMPLE = GOOD + BAD


def judged(human: list[int], judge: list[int]) -> tuple[CalibrationMetrics, tuple[str, ...]]:
    metrics = compute_calibration_metrics(human, judge)
    verdict = calibration_verdict(metrics, "subjective")
    assert verdict.passed is not bool(verdict.reasons)
    return metrics, verdict.reasons


def test_both_kinds_of_mistakes_are_shown() -> None:
    metrics, reasons = judged(SAMPLE, [0] * 2 + [1] * 38 + [0] * 9 + [1])
    assert metrics.error_class_recall == 0.9 and metrics.good_refused_share == 0.05
    assert (metrics.good_answers, metrics.bad_answers) == (40, 10)
    assert not reasons
    assert {"good_refused_share", "good_answers", "bad_answers"} <= metrics.as_dict().keys()


def test_the_limits_themselves_still_pass() -> None:
    metrics, reasons = judged([1] * 50 + [0] * 50, [0] * 5 + [1] * 45 + [0] * 45 + [1] * 5)
    assert (metrics.error_class_recall, metrics.good_refused_share) == (0.9, 0.1)
    assert not reasons


def test_too_many_refused_good_answers_do_not_pass() -> None:
    _, reasons = judged([1] * 100 + [0] * 100, [0] * 11 + [1] * 89 + [0] * 100)
    assert reasons == ("good_refused_share_above:0.1",)


def test_too_many_missed_mistakes_do_not_pass() -> None:
    _, reasons = judged([1] * 100 + [0] * 100, [1] * 100 + [0] * 89 + [1] * 11)
    assert reasons == ("error_class_recall_below:0.9",)


def test_a_judge_that_refuses_everything_is_named() -> None:
    _, reasons = judged(SAMPLE, [0] * 50)
    assert "judge_refuses_everything" in reasons and "judge_accepts_everything" not in reasons


def test_a_judge_that_accepts_everything_is_named() -> None:
    _, reasons = judged(SAMPLE, [1] * 50)
    assert "judge_accepts_everything" in reasons and "judge_refuses_everything" not in reasons


@pytest.mark.parametrize(
    ("human", "expected"),
    [
        ([1] * 25 + [0] * 24, ("sample_too_small:49<50",)),
        ([1] * 41 + [0] * 9, ("too_few_bad_answers:9<10",)),
        ([1] * 9 + [0] * 41, ("too_few_good_answers:9<10",)),
        ([1] * 5 + [0] * 5, None),
    ],
)
def test_a_perfect_judge_does_not_pass_with_too_few_answers(
    human: list[int], expected: tuple[str, ...] | None
) -> None:
    _, reasons = judged(human, human)
    if expected is None:
        expected = (
            "sample_too_small:10<50",
            "too_few_bad_answers:5<10",
            "too_few_good_answers:5<10",
        )
    assert reasons == expected


@pytest.mark.parametrize(
    ("label", "reason"), [(1, "no_error_class_samples"), (0, "no_good_samples")]
)
def test_a_sample_of_one_kind_is_named(label: int, reason: str) -> None:
    metrics, reasons = judged([label] * 50, [label] * 50)
    assert reason in reasons and not any("everything" in r or "too_few" in r for r in reasons)
    assert (metrics.good_refused_share is None) is (label == 0)


Labels = list[dict[str, object]]


def labels_of_sample() -> Labels:
    return [
        {"case_id": f"c{i}", "rubric": "tone", "human_label": h, "judge_label": h}
        for i, h in enumerate(SAMPLE)
    ]


def calibrate(tmp_path: Path, rows: Labels) -> int:
    strata = ("typical", "rare_stop_topic", "adversarial")
    golden, labels = tmp_path / "golden.jsonl", tmp_path / "labels.jsonl"
    golden.write_text("\n".join(json.dumps({"stratum": s}) for s in strata), encoding="utf-8")
    labels.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    argv = ["evals", "run", "--tier", "calibration", "--fixtures", str(golden)]
    return saf_cli([*argv, "--calibration", str(labels)])


def test_the_command_shows_both_numbers_and_the_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert calibrate(tmp_path, [{**row, "judge_label": 0} for row in labels_of_sample()]) == 1
    tone = json.loads(capsys.readouterr().out)["tiers"]["calibration"]["rubrics"]["tone"]
    assert (tone["error_class_recall"], tone["good_refused_share"]) == (1.0, 1.0)
    assert tone["passed"] is False and "judge_refuses_everything" in tone["reasons"]


def test_a_repeated_label_is_no_second_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = labels_of_sample()
    assert calibrate(tmp_path, rows) == 0
    other_rubric = [{**row, "rubric": "source_grounding"} for row in rows]
    assert calibrate(tmp_path, [*rows, *other_rubric]) == 0
    capsys.readouterr()
    assert calibrate(tmp_path, [*rows[:-1], {**rows[0], "human_label": 0}]) == 2
    error = capsys.readouterr().err
    assert "tone" in error and "twice" in error


@pytest.mark.parametrize("case_id", [None, "", "  ", 7])
def test_a_label_names_its_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], case_id: object
) -> None:
    first, *rest = labels_of_sample()
    assert calibrate(tmp_path, [{**first, "case_id": case_id}, *rest]) == 2
    assert "case_id" in capsys.readouterr().err
