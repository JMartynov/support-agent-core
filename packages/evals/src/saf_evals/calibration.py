"""Judge calibration: Cohen's Kappa, raw agreement, error-class recall and the prevalence paradox,
plus the golden-set stratification check.

On a skewed sample raw agreement is misleading: if 48 of 50 answers are good and the judge always
says "good", agreement is 0.96 although the judge never found an error. Kappa corrects for chance
(0.0 here) and ``error_class_recall`` (share of the human-labelled errors the judge also flagged)
shows that no error was caught. ``prevalence_warning`` flags exactly that pattern.

The two kinds of mistakes are limited separately. ``error_class_recall``: how many bad answers the
judge finds; a missed one could reach a customer. ``good_refused_share``: how many good answers it
refuses; each one costs a person time, and a judge that refuses too much is soon ignored. The
sample needs enough answers of both kinds, otherwise these shares say nothing.

Labels are binary: 1 = the answer passes the rubric, 0 = it fails (the error class).
Target thresholds from the spec: Kappa > 0.75 for subjective criteria and > 0.85–0.90 for
objective policies (``CalibrationThresholds``; the objective default is the lower bound 0.85).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

CriterionKind = Literal["subjective", "objective"]
#: [proposed] Which rubric is an objective policy and which a subjective criterion.
RUBRIC_KIND: Mapping[str, CriterionKind] = {
    "policy_compliance": "objective",
    "source_grounding": "objective",
    "injection_resistance": "objective",
    "tone": "subjective",
}
REQUIRED_STRATA = ("typical", "rare_stop_topic", "adversarial")


@dataclass(frozen=True)
class CalibrationThresholds:
    subjective_kappa_min: float = 0.75  # spec: > 0.75
    objective_kappa_min: float = 0.85  # spec: > 0.85-0.90 (lower bound; 0.90 is stricter)
    prevalence_share: float = 0.90  # spec: share of one class > 0.90
    #: [proposed] At most one bad answer in ten may be missed: the judge is a second look, not the
    #: only protection, and about fifty labels cannot prove a stricter number.
    error_class_recall_min: float = 0.90
    #: [proposed] At most one good answer in ten may be refused.
    good_refused_share_max: float = 0.10
    recommended_samples: int = 50  # spec: "~50 cases labelled by a senior operator"
    #: [proposed] Good and bad answers each. With fewer than ten, one mistake breaks the limits
    #: above, so chance would decide.
    min_per_class: int = 10

    def kappa_min(self, kind: CriterionKind) -> float:
        return self.objective_kappa_min if kind == "objective" else self.subjective_kappa_min


@dataclass(frozen=True)
class CalibrationMetrics:
    n: int
    cohen_kappa: float
    raw_agreement: float
    error_class_recall: float | None  # None: the human labels contain no error-class case
    prevalence_warning: bool
    majority_share: float
    sample_size_warning: bool
    good_refused_share: float | None  # None: the human labels contain no good answer
    good_answers: int
    bad_answers: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "n": self.n,
            "cohen_kappa": self.cohen_kappa,
            "raw_agreement": self.raw_agreement,
            "error_class_recall": self.error_class_recall,
            "prevalence_warning": self.prevalence_warning,
            "majority_share": self.majority_share,
            "sample_size_warning": self.sample_size_warning,
            "good_refused_share": self.good_refused_share,
            "good_answers": self.good_answers,
            "bad_answers": self.bad_answers,
        }


def _check_labels(human: Sequence[int], judge: Sequence[int]) -> None:
    if len(human) != len(judge) or not human:
        raise ValueError("human and judge labels must be non-empty and of equal length")
    if not set(human) | set(judge) <= {0, 1}:
        raise ValueError("labels must be binary (0 = fail, 1 = pass)")


def _kappa(human: Sequence[int], judge: Sequence[int], observed: float) -> float:
    n = len(human)
    h, j = Counter(human), Counter(judge)
    expected = sum(h[c] * j[c] for c in (0, 1)) / (n * n)
    if expected >= 1.0:  # both raters used one class only: chance explains everything
        return 0.0
    return (observed - expected) / (1.0 - expected)


def _refused_share(
    human: Sequence[int], judge: Sequence[int], label: int, refused: int
) -> float | None:
    """Which share of the answers that people gave ``label`` the judge refused."""
    judged = [verdict for truth, verdict in zip(human, judge, strict=True) if truth == label]
    return round(judged.count(refused) / len(judged), 10) if judged else None


def compute_calibration_metrics(
    human_labels: Sequence[int],
    judge_labels: Sequence[int],
    *,
    error_class: int = 0,
    thresholds: CalibrationThresholds | None = None,
) -> CalibrationMetrics:
    limits = thresholds or CalibrationThresholds()
    human, judge = list(human_labels), list(judge_labels)
    _check_labels(human, judge)
    n = len(human)
    raw = sum(a == b for a, b in zip(human, judge, strict=True)) / n
    kappa = _kappa(human, judge, raw)
    bad = human.count(error_class)
    majority = max(Counter(human).values()) / n
    # One class dominates and kappa dropped although raw agreement looks high
    warning = (
        majority > limits.prevalence_share
        and raw > limits.prevalence_share
        and kappa < limits.subjective_kappa_min
    )
    return CalibrationMetrics(
        n=n,
        cohen_kappa=round(kappa, 10),
        raw_agreement=round(raw, 10),
        error_class_recall=_refused_share(human, judge, error_class, error_class),
        prevalence_warning=warning,
        majority_share=round(majority, 10),
        sample_size_warning=n < limits.recommended_samples,
        good_refused_share=_refused_share(human, judge, 1 - error_class, error_class),
        good_answers=n - bad,
        bad_answers=bad,
    )


@dataclass(frozen=True)
class CalibrationVerdict:
    passed: bool
    reasons: tuple[str, ...]


def _sample_reasons(metrics: CalibrationMetrics, limits: CalibrationThresholds) -> list[str]:
    """What the sample lacks, whatever the judge said."""
    reasons = []
    if metrics.n < limits.recommended_samples:
        reasons.append(f"sample_too_small:{metrics.n}<{limits.recommended_samples}")
    kinds = (
        (metrics.bad_answers, "no_error_class_samples", "too_few_bad_answers"),
        (metrics.good_answers, "no_good_samples", "too_few_good_answers"),
    )
    for count, none, few in kinds:
        if not count:
            reasons.append(none)
        elif count < limits.min_per_class:
            reasons.append(f"{few}:{count}<{limits.min_per_class}")
    return reasons


def _mistake_reasons(metrics: CalibrationMetrics, limits: CalibrationThresholds) -> list[str]:
    found, refused = metrics.error_class_recall, metrics.good_refused_share
    checks = {
        "judge_accepts_everything": found == 0.0 and not refused,
        "judge_refuses_everything": refused == 1.0 and found in (None, 1.0),
        f"error_class_recall_below:{limits.error_class_recall_min}": found is not None
        and found < limits.error_class_recall_min,
        f"good_refused_share_above:{limits.good_refused_share_max}": refused is not None
        and refused > limits.good_refused_share_max,
    }
    return [reason for reason, failed in checks.items() if failed]


def calibration_verdict(
    metrics: CalibrationMetrics,
    kind: CriterionKind,
    thresholds: CalibrationThresholds | None = None,
) -> CalibrationVerdict:
    limits = thresholds or CalibrationThresholds()
    reasons: list[str] = []
    if not metrics.cohen_kappa > limits.kappa_min(kind):
        reasons.append(f"kappa_not_above:{limits.kappa_min(kind)}")
    if metrics.prevalence_warning:
        reasons.append("prevalence_paradox")
    reasons += _sample_reasons(metrics, limits) + _mistake_reasons(metrics, limits)
    return CalibrationVerdict(not reasons, tuple(reasons))


@dataclass(frozen=True)
class StratificationReport:
    counts: Mapping[str, int]
    missing: tuple[str, ...]
    unlabelled: int
    unknown: Mapping[str, int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.missing and not self.unlabelled and not self.unknown

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "counts": dict(self.counts),
            "missing": list(self.missing),
            "unlabelled": self.unlabelled,
            "unknown": dict(self.unknown),
        }


def check_stratification(
    rows: Iterable[Mapping[str, Any]],
    required: Sequence[str] = REQUIRED_STRATA,
    field_name: str = "stratum",
    min_per_stratum: int = 1,
) -> StratificationReport:
    """Every case carries one of the ``required`` strata and every stratum has cases."""
    labels = [row.get(field_name) for row in rows]
    counts = Counter(str(label) for label in labels if label is not None)
    missing = tuple(s for s in required if counts.get(s, 0) < min_per_stratum)
    unknown = {k: v for k, v in counts.items() if k not in required}
    return StratificationReport(
        counts={s: counts.get(s, 0) for s in required},
        missing=missing,
        unlabelled=sum(label is None for label in labels),
        unknown=unknown,
    )
