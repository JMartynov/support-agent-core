"""Graceful degradation of a run.

``kill_switch``: AI is off for the tenant (0 model calls). ``ai_unavailable``: every LLM upstream
failed or its breaker is OPEN. ``prompt_guard``: per-ticket data was found in the static prompt
prefix, so the request was not sent. ``paid_calls_refused``: every model of the chain may cost
money and ``llm.paid_calls`` does not allow that. ``daily_limit_reached``: the money of the day is
used up. ``daily_limit_not_checked``: the limit could not be checked. In every case the run keeps
its deterministic enrichment (SLA timers, FTS5 knowledge links, the missing-field checklist) and
ends in an internal note; ``ai_unavailable``, ``prompt_guard`` and ``daily_limit_not_checked``
runs, and those that were switched off or ran out of time half-way (``switched_off``,
``time_limit``), are always a human decision (``HITL_PAUSE`` with a reason of their own) so the
ticket reaches the operators' queue and is never lost.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from ..gateway.errors import RunTimeUpError, SwitchedOffError
from ..llm_router.contracts import (
    AI_UNAVAILABLE,
    DAILY_LIMIT_NOT_CHECKED,
    DAILY_LIMIT_REACHED,
    PAID_CALLS_REFUSED,
    PaidCallRefusedError,
)
from ..models import PolicyAction, PolicyDecision
from .context import RunContext

log = logging.getLogger(__name__)
KILL_SWITCH_MODE = "kill_switch"
AI_UNAVAILABLE_MODE = "ai_unavailable"
PROMPT_GUARD_MODE = "prompt_guard"
#: The switch was turned while the run was working: a person gets the half-done ticket.
SWITCHED_OFF_MODE = "switched_off"
TIME_LIMIT_MODE = "time_limit"
#: Like the switch: AI is off on purpose, so it is no reason for a human decision.
PAID_CALLS_MODE = "paid_calls_refused"
DAILY_LIMIT_MODE = "daily_limit_reached"
#: Something is broken here, unlike with the two above: a person must know.
LIMIT_NOT_CHECKED_MODE = "daily_limit_not_checked"
_REFUSED_MODES: Mapping[str, str] = {
    PAID_CALLS_REFUSED: PAID_CALLS_MODE,
    DAILY_LIMIT_REACHED: DAILY_LIMIT_MODE,
    DAILY_LIMIT_NOT_CHECKED: LIMIT_NOT_CHECKED_MODE,
}
PROMPT_PREFIX_LEAK = "PROMPT_PREFIX_LEAK"
#: Degraded mode → the reason of the forced human decision.
HUMAN_REASONS: Mapping[str, str] = {
    SWITCHED_OFF_MODE: "switched_off_during_run",
    TIME_LIMIT_MODE: "run_time_limit",
    AI_UNAVAILABLE_MODE: "ai_unavailable",
    PROMPT_GUARD_MODE: "prompt_prefix_leak",
    LIMIT_NOT_CHECKED_MODE: "daily_limit_not_checked",
}


def _degrade(ctx: RunContext, mode: str, error_code: str, exc: Exception) -> None:
    """Drop every model product (a partial answer is not used) and record the status."""
    ctx.degraded_mode = mode
    ctx.error_code = error_code
    ctx.triage = ctx.draft = ctx.handoff = ctx.grounding = None
    ctx.invalid_proposal = False
    log.warning(
        "run degraded mode=%s run=%s state=%s error=%s",
        mode,
        ctx.run_id,
        ctx.machine.state,
        type(exc).__name__,
    )


def mark_ai_unavailable(ctx: RunContext, exc: Exception) -> None:
    _degrade(ctx, AI_UNAVAILABLE_MODE, AI_UNAVAILABLE, exc)


def mark_paid_refused(ctx: RunContext, exc: PaidCallRefusedError) -> None:
    _degrade(ctx, _REFUSED_MODES[exc.code], exc.code, exc)


def mark_switched_off(ctx: RunContext, exc: SwitchedOffError) -> None:
    _degrade(ctx, SWITCHED_OFF_MODE, exc.code, exc)


def mark_time_up(ctx: RunContext, exc: RunTimeUpError) -> None:
    _degrade(ctx, TIME_LIMIT_MODE, exc.code, exc)


def mark_prefix_leak(ctx: RunContext, exc: Exception) -> None:
    _degrade(ctx, PROMPT_GUARD_MODE, PROMPT_PREFIX_LEAK, exc)


def degrade_to_human(decision: PolicyDecision, reason: str) -> PolicyDecision:
    """``AUTO_INTERNAL_NOTE`` becomes ``HITL_PAUSE``; ``BLOCK`` (no note capability) stays, with the
    reason and the risk that make the runner ask a person."""
    reasons = [r for r in decision.reasons if r != "internal_note_only"]
    risk = "MEDIUM" if decision.risk_level == "LOW" else decision.risk_level
    action: PolicyAction = "BLOCK" if decision.action == "BLOCK" else "HITL_PAUSE"
    return PolicyDecision(risk_level=risk, action=action, reasons=[*reasons, reason])
