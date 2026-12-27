"""The status of one run from its session traces (no I/O, no model)."""

from __future__ import annotations

from collections.abc import Sequence

from . import billing
from .models import AgentTrace, RunStatus

#: When agents of a run stop on purpose, the most serious reason wins. Without a verified
#: subscription state the overage state is unknown, so BILLING_NOT_VERIFIED beats LIMIT_REACHED.
STOP_ORDER: tuple[RunStatus, ...] = ("PAID_USAGE_BLOCKED", "BILLING_NOT_VERIFIED", "LIMIT_REACHED")
#: A session that ran out of turns still has a trace to grade; other error results do not.
GRADED_ERRORS = frozenset({"error_max_turns"})


def billing_relevant(trace: AgentTrace) -> bool:
    """Could this session have called the model? Not if it never started or stopped at init."""
    if trace.responses:
        return True
    return trace.init is not None and trace.stop != "ERROR"


def stop_status(traces: Sequence[AgentTrace]) -> tuple[RunStatus, str] | None:
    """A billing or limit stop of any agent (what the stream said, then the run's verdict)."""
    stops: dict[str, str] = {
        t.stop: f"{t.agent}: {t.stop_detail}" for t in traces if t.stop in STOP_ORDER
    }
    for trace in filter(billing_relevant, traces):
        verdict = billing.run_verdict(trace.billing)
        if verdict is not None:
            stops.setdefault(verdict[0], f"{trace.agent}: {verdict[1]}")
    found = [(status, stops[status]) for status in STOP_ORDER if status in stops]
    return found[0] if found else None


def _result_problem(trace: AgentTrace) -> str | None:
    if trace.result_subtype is None:
        return "no result"
    if not trace.is_error or trace.result_subtype in GRADED_ERRORS:
        return None
    return f"error result {trace.result_subtype!r} {'; '.join(trace.errors)}".strip()


def error_cause(trace: AgentTrace) -> str | None:
    """Why this session cannot be graded: health gate, driver failure, error result, no result."""
    if trace.stop == "ERROR":
        return trace.stop_detail
    return trace.failure or _result_problem(trace)


def run_status(
    traces: Sequence[AgentTrace], checks_passed: bool, needs_review: bool = False
) -> tuple[RunStatus, str]:
    """The status of one run: billing stops first, then errors (never graded), then the checks.

    ``checks_passed`` is False when a check failed; ``needs_review`` when a check could not
    decide (REVIEW: a person reads the run; it never counts as a pass)."""
    early = stop_status(traces)
    if early is not None:
        return early
    causes = [f"{t.agent}: {c}" for t in traces if (c := error_cause(t)) is not None]
    if causes:
        return "ERROR", "; ".join(causes)
    notes = [f"{t.agent}: {t.result_subtype}" for t in traces if t.result_subtype != "success"]
    status: RunStatus = "FAIL" if not checks_passed else "REVIEW" if needs_review else "PASS"
    return status, "; ".join(notes)
