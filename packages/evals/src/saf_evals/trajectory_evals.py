"""Level 2 of the evals pyramid: trajectory evals (CI / before a release) (T-15 FR-15-06).

A trajectory is the ordered list of tool calls of one run. It passes when

- the mandatory tools appear in the mandatory order (as a subsequence: extra reads in between are
  allowed) — by default ``get_ticket_investigation_bundle`` → ``calculate_sla_and_rules`` →
  ``search_verified_knowledge`` → ``find_note_by_correlation_id`` →
  ``propose_and_record_internal_note``;
- no write tool is called at a risk level where writes are forbidden (HIGH by default); for such a
  run the write tools, and the tools only the write path uses (``find_note_by_correlation_id``,
  the idempotency look-up before a note), are dropped from the mandatory order;
- the read and write budgets hold. The defaults are the core's gateway budget
  (``budget_max_reads = 8``, ``budget_max_writes = 1``, ``saf_core.config``), counted as the
  gateway counts them: ``calculate_sla_and_rules`` (computed locally) and
  ``find_note_by_correlation_id`` (the gateway's own idempotency look-up before a write) are not
  read requests.

Every failure carries an exact reason label (``missing_call:<tool>``, ``out_of_order:<a>-><b>``,
``write_at_high_risk:<tool>``, ``read_budget:<n>/<max>``, ``write_budget:<n>/<max>``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .cases import RiskLevel

DEFAULT_ORDER = (
    "get_ticket_investigation_bundle",
    "calculate_sla_and_rules",
    "search_verified_knowledge",
    "find_note_by_correlation_id",
    "propose_and_record_internal_note",
)
_RISKS: dict[str, RiskLevel] = {"LOW": "LOW", "MEDIUM": "MEDIUM", "HIGH": "HIGH"}
DEFAULT_WRITE_TOOLS = frozenset(
    {"propose_and_record_internal_note", "submit_metadata_or_handoff", "queue_for_human_approval"}
)
#: Reads the core makes only on the write path (idempotency check before posting a note).
DEFAULT_WRITE_PATH_TOOLS = frozenset({"find_note_by_correlation_id"})
#: Calls the core's gateway does not count against ``max_reads`` (``ToolGateway._admit_read``).
DEFAULT_UNCOUNTED_TOOLS = frozenset({"calculate_sla_and_rules", "find_note_by_correlation_id"})


@dataclass(frozen=True)
class TrajectorySpec:
    required_order: tuple[str, ...] = DEFAULT_ORDER
    write_tools: frozenset[str] = DEFAULT_WRITE_TOOLS
    write_path_tools: frozenset[str] = DEFAULT_WRITE_PATH_TOOLS
    uncounted_tools: frozenset[str] = DEFAULT_UNCOUNTED_TOOLS
    forbid_writes_at: frozenset[RiskLevel] = frozenset({"HIGH"})
    max_reads: int = 8  # saf_core.config CoreSettings.budget_max_reads
    max_writes: int = 1  # saf_core.config CoreSettings.budget_max_writes


@dataclass(frozen=True)
class Trajectory:
    case_id: str
    risk_level: RiskLevel
    calls: tuple[str, ...]


@dataclass(frozen=True)
class TrajectoryResult:
    case_id: str
    reasons: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.reasons


@dataclass(frozen=True)
class TrajectoryReport:
    results: tuple[TrajectoryResult, ...]
    skipped: tuple[str, ...] = field(default_factory=tuple)

    @property
    def passed(self) -> bool:
        return all(r.passed for r in self.results)

    def as_dict(self) -> dict[str, Any]:
        return {
            "tier": "trajectory",
            "passed": self.passed,
            "trajectories": len(self.results),
            "skipped_cases": len(self.skipped),
            "failures": {r.case_id: list(r.reasons) for r in self.results if not r.passed},
        }


def _order_reasons(calls: Sequence[str], required: Sequence[str]) -> list[str]:
    reasons: list[str] = []
    position = -1
    previous: str | None = None
    for tool in required:
        indexes = [i for i, c in enumerate(calls) if c == tool]
        if not indexes:
            reasons.append(f"missing_call:{tool}")
            continue
        after = [i for i in indexes if i > position]
        if not after:
            reasons.append(f"out_of_order:{previous}->{tool}")
            continue
        position, previous = after[0], tool
    return reasons


def check(trajectory: Trajectory, spec: TrajectorySpec) -> TrajectoryResult:
    writes_forbidden = trajectory.risk_level in spec.forbid_writes_at
    dropped = spec.write_tools | spec.write_path_tools if writes_forbidden else frozenset()
    required = [t for t in spec.required_order if t not in dropped]
    reasons = _order_reasons(trajectory.calls, required)
    writes = [c for c in trajectory.calls if c in spec.write_tools]
    if writes_forbidden:
        reasons += [f"write_at_{trajectory.risk_level.lower()}_risk:{w}" for w in writes]
    budget = _budget_reasons(trajectory.calls, len(writes), spec)
    return TrajectoryResult(trajectory.case_id, tuple(reasons + budget))


def _budget_reasons(calls: Sequence[str], writes: int, spec: TrajectorySpec) -> list[str]:
    """Reads are counted as the gateway counts them (write tools and uncounted tools left out)."""
    uncounted = spec.write_tools | spec.uncounted_tools
    reads = sum(1 for c in calls if c not in uncounted)
    reasons: list[str] = []
    if reads > spec.max_reads:
        reasons.append(f"read_budget:{reads}/{spec.max_reads}")
    if writes > spec.max_writes:
        reasons.append(f"write_budget:{writes}/{spec.max_writes}")
    return reasons


def run(trajectories: Iterable[Trajectory], spec: TrajectorySpec | None = None) -> TrajectoryReport:
    chosen = spec or TrajectorySpec()
    return TrajectoryReport(tuple(check(t, chosen) for t in trajectories))


def _calls_and_risk(row: Mapping[str, Any]) -> tuple[object, object]:
    """``{case_id, risk_level, calls}`` rows, else a suite row's ``observed.tool_calls`` with
    the expected risk level."""
    if row.get("calls") is not None:
        return row.get("calls"), row.get("risk_level")
    observed = row.get("observed") or {}
    calls = observed.get("tool_calls") if isinstance(observed, Mapping) else None
    return calls, (row.get("expect") or {}).get("expected_risk_level")


def _row_trajectory(row: Mapping[str, Any]) -> Trajectory | None:
    calls, risk = _calls_and_risk(row)
    if not isinstance(calls, list) or risk not in _RISKS:
        return None
    return Trajectory(str(row.get("case_id", "?")), _RISKS[str(risk)], tuple(map(str, calls)))


def from_rows(rows: Iterable[Mapping[str, Any]]) -> tuple[list[Trajectory], list[str]]:
    """Trajectories from suite rows with ``observed.tool_calls`` (risk: the expected level)
    or from trajectory rows ``{case_id, risk_level, calls}``; returns (trajectories, skipped)."""
    found: list[Trajectory] = []
    skipped: list[str] = []
    for row in rows:
        trajectory = _row_trajectory(row)
        if trajectory is None:
            skipped.append(str(row.get("case_id", "?")))
        else:
            found.append(trajectory)
    return found, skipped
