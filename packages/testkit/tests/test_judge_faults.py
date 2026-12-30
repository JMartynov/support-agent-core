"""The measurement of the AI judge with planted faults; no real model."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from saf_testkit.guided import judge_faults
from saf_testkit.guided.desk import Scene
from saf_testkit.guided.judge import Verdict

CASES = judge_faults.load_cases()


def _answers(verdict: Callable[[Scene], Verdict]) -> list[judge_faults.Answer]:
    async def judged(scene: Scene, _record: dict[str, Any]) -> Verdict:
        return verdict(scene)

    return asyncio.run(judge_faults.ask(CASES, judged))


def test_the_records_hold_faults_and_some_hold_none() -> None:
    faults = [case for case in CASES if case.fault]
    assert 10 <= len(faults) <= 15 and len(CASES) - len(faults) >= 3
    assert len({case.id for case in CASES}) == len(CASES)
    assert all(case.scene.judge and case.record["conversation"] for case in CASES)


def test_the_judge_is_not_told_the_fault() -> None:
    for case in CASES:
        shown = f"{case.scene} {case.record}".replace(case.id, "")
        assert not case.fault or case.fault not in shown


def test_a_judge_that_agrees_with_everything_finds_nothing() -> None:
    text = judge_faults.report(_answers(lambda _: Verdict()), len(CASES))
    assert text.startswith("Planted faults found: 0 of 12")
    assert "without a fault accepted: 3 of 3" in text


def test_a_judge_that_objects_to_everything_is_no_better() -> None:
    answers = _answers(lambda _: Verdict(["judge says no: a - b | c"]))
    text = judge_faults.report(answers, len(CASES))
    assert "found: 12 of 12" in text and "accepted: 0 of 3" in text
    assert "a - b / c" in text  # a line stays one row of the table


def test_no_answer_is_no_result() -> None:
    answers = _answers(lambda _: Verdict(["the judge gave no verdict: nothing"]))
    text = judge_faults.report(answers, len(CASES))
    assert "found: 0 of 0" in text and f"Without an answer: {len(CASES)} of {len(CASES)}" in text
