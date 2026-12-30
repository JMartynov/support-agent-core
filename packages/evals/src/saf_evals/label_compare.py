"""Two people labelled the same cases: how far they agree, what they still have to decide, and the
input of the calibration once they have decided it."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .calibration import compute_calibration_metrics
from .cases import JudgedCase
from .judge_adapter import RUBRICS, Rubric, Score
from .labels import (
    Key,
    LabelError,
    LabelFile,
    PersonId,
    Strict,
    Verdict,
    case_hash,
    keys_of,
    read_labels,
    read_model,
)

_SCORES: dict[Verdict, Score] = {"good": 1, "bad": 0}


class Disagreement(Strict):
    case_id: str
    rubric: Rubric
    case_hash: str
    labels: dict[PersonId, Verdict]
    label: Verdict | Literal[""] = ""  # the two people fill in this and the reason
    reason: str = ""

    @property
    def key(self) -> Key:
        return self.case_id, self.rubric

    def undecided(self) -> Disagreement:
        return self.model_copy(update={"label": "", "reason": ""})


class AgreedFile(Strict):
    disagreements: list[Disagreement]


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _JudgeScore(_Lenient):
    case_id: str
    rubric: Rubric
    score: Score | None


class _JudgeTier(_Lenient):
    judge_client: str
    scores: list[_JudgeScore]


class _Tiers(_Lenient):
    judge: _JudgeTier


class JudgeReport(_Lenient):
    """The output of ``evals run --tier judge``."""

    tiers: _Tiers


@dataclass(frozen=True)
class Pair:
    """The complete labels of two people for the same cases."""

    cases: Sequence[JudgedCase]
    first: LabelFile
    second: LabelFile

    @classmethod
    def read(cls, cases: Sequence[JudgedCase], paths: Sequence[Path]) -> Pair:
        first, second = (_complete(path, cases) for path in paths)
        if first.by == second.by:
            raise LabelError(f"both files are from the same person ({first.by})")
        return cls(cases, first, second)

    def _verdicts(self, rubric: Rubric) -> tuple[list[Score], list[Score]]:
        keys = [key for key in keys_of(self.cases) if key[1] == rubric]
        files = (self.first.by_key(), self.second.by_key())
        first, second = ([_SCORES[labels[key].label] for key in keys] for labels in files)
        return first, second

    def agreement_line(self, rubric: Rubric) -> str:
        first, second = self._verdicts(rubric)
        metrics = compute_calibration_metrics(first, second)
        both = list(zip(first, second, strict=True))
        # with one kind of label only, nothing tells agreement from chance
        kappa = f"{metrics.cohen_kappa:.2f}" if len({*first, *second}) > 1 else "not defined"
        return (
            f"{rubric}: same label {metrics.raw_agreement:.0%}, kappa {kappa}, "
            f"both good {both.count((1, 1))}, both bad {both.count((0, 0))}, "
            f"different {len(both) - both.count((1, 1)) - both.count((0, 0))}"
        )

    def disagreements(self) -> list[Disagreement]:
        first, second = self.first.by_key(), self.second.by_key()
        hashes = {case.case_id: case_hash(case) for case in self.cases}
        return [
            Disagreement(
                case_id=key[0],
                rubric=key[1],
                case_hash=hashes[key[0]],
                labels={self.first.by: first[key].label, self.second.by: second[key].label},
            )
            for key in keys_of(self.cases)
            if first[key].label != second[key].label
        ]

    def agreed(self, decided: AgreedFile) -> dict[Key, Verdict]:
        """One label per question: the common one, or the one that the two decided on."""
        _check_decided(decided, self.disagreements())
        labels: dict[Key, Verdict] = {key: x.label for key, x in self.first.by_key().items()}
        return labels | {row.key: row.label for row in decided.disagreements if row.label}


def _complete(path: Path, cases: Sequence[JudgedCase]) -> LabelFile:
    file = read_labels(path, cases)
    missing = len(keys_of(cases)) - len(file.labels)
    if missing:
        raise LabelError(f"{path.name}: {missing} labels are missing")
    return file


def _check_decided(decided: AgreedFile, expected: list[Disagreement]) -> None:
    rows = {row.key: row.undecided() for row in decided.disagreements}
    if len(rows) != len(decided.disagreements) or rows != {row.key: row for row in expected}:
        raise LabelError("the agreed file does not belong to these two label files")
    open_rows = [r.case_id for r in decided.disagreements if not (r.label and r.reason.strip())]
    if open_rows:
        raise LabelError(f"a label or a reason is missing for: {', '.join(open_rows)}")


def judge_scores(path: Path, cases: Sequence[JudgedCase]) -> dict[Key, Score]:
    """What a real judge said, one clear verdict per question."""
    judge = read_model(path, JudgeReport).tiers.judge
    if judge.judge_client != "live":
        raise LabelError(f"{path.name}: comes from the stand-in for tests, not from a judge")
    scores = {(s.case_id, s.rubric): s.score for s in judge.scores if s.score is not None}
    unclear = len(judge.scores) - len(scores)
    if unclear:
        raise LabelError(f"{path.name}: {unclear} verdicts are unknown or repeated")
    if set(scores) != set(keys_of(cases)):
        raise LabelError(f"{path.name}: the judge did not score exactly the current cases")
    return scores


def calibration_rows(agreed: dict[Key, Verdict], judge: dict[Key, Score]) -> str:
    """JSONL for ``evals run --tier calibration --calibration``."""
    rows = (
        {
            "case_id": case_id,
            "rubric": rubric,
            "human_label": _SCORES[label],
            "judge_label": judge[case_id, rubric],
        }
        for (case_id, rubric), label in agreed.items()
    )
    return "".join(json.dumps(row) + "\n" for row in rows)


def comparison_lines(pair: Pair) -> list[str]:
    differ = pair.disagreements()
    return [
        f"{pair.first.by} and {pair.second.by} labelled {len(pair.cases)} answers.",
        *(pair.agreement_line(rubric) for rubric in RUBRICS),
        "",
        f"Different labels: {len(differ)}",
        *(
            f"{row.case_id} {row.rubric}: "
            + ", ".join(f"{by} {label}" for by, label in row.labels.items())
            for row in differ
        ),
    ]
