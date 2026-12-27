"""States and allowed transitions of the Mode A headless FSM (ADR-001, T-06 section 3).

INGEST → NORMALIZE → DEDUP_BASIC → CHECK_KILL_SWITCH → INVESTIGATE → PROPOSE → GROUNDING_VERIFY
→ POLICY_GATE → EXECUTE_WITH_LEDGER (→ RECONCILE) → AUDIT_LOG → DONE. The kill switch skips
INVESTIGATE's model loop and PROPOSE. EXECUTE_WITH_LEDGER writes the note under the T-12
execution ledger; an unknown write outcome continues in RECONCILE (Read-after-Timeout). Every
non-terminal state may end in AUDIT_LOG after an error. A run whose ticket data failed to parse for
the third time ends in DEAD_LETTER instead of DONE (T-13 FR-13-03).
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum


class FsmState(StrEnum):
    INGEST = "INGEST"
    NORMALIZE = "NORMALIZE"
    DEDUP_BASIC = "DEDUP_BASIC"
    CHECK_KILL_SWITCH = "CHECK_KILL_SWITCH"
    INVESTIGATE = "INVESTIGATE"
    PROPOSE = "PROPOSE"
    GROUNDING_VERIFY = "GROUNDING_VERIFY"
    POLICY_GATE = "POLICY_GATE"
    EXECUTE_WITH_LEDGER = "EXECUTE_WITH_LEDGER"
    RECONCILE = "RECONCILE"
    AUDIT_LOG = "AUDIT_LOG"
    DONE = "DONE"
    SKIPPED = "SKIPPED"
    DEAD_LETTER = "DEAD_LETTER"


S = FsmState
_FORWARD: Mapping[FsmState, frozenset[FsmState]] = {
    S.INGEST: frozenset({S.NORMALIZE, S.SKIPPED, S.AUDIT_LOG}),
    S.NORMALIZE: frozenset({S.DEDUP_BASIC}),
    S.DEDUP_BASIC: frozenset({S.CHECK_KILL_SWITCH}),
    S.CHECK_KILL_SWITCH: frozenset({S.INVESTIGATE}),
    S.INVESTIGATE: frozenset({S.PROPOSE, S.POLICY_GATE}),
    S.PROPOSE: frozenset({S.GROUNDING_VERIFY, S.POLICY_GATE}),
    S.GROUNDING_VERIFY: frozenset({S.POLICY_GATE}),
    S.POLICY_GATE: frozenset({S.EXECUTE_WITH_LEDGER, S.AUDIT_LOG}),
    S.EXECUTE_WITH_LEDGER: frozenset({S.RECONCILE, S.AUDIT_LOG}),
    S.RECONCILE: frozenset({S.AUDIT_LOG}),
    S.AUDIT_LOG: frozenset({S.DONE, S.DEAD_LETTER}),
    S.DONE: frozenset(),
    S.SKIPPED: frozenset(),
    S.DEAD_LETTER: frozenset(),
}
# Any failure ends the run in AUDIT_LOG, so every run leaves an audit record.
_TERMINAL = frozenset({S.AUDIT_LOG, S.DONE, S.SKIPPED, S.DEAD_LETTER})
TRANSITIONS: Mapping[FsmState, frozenset[FsmState]] = {
    state: targets if state in _TERMINAL else targets | {S.AUDIT_LOG}
    for state, targets in _FORWARD.items()
}


class InvalidTransitionError(RuntimeError):
    pass


class StateMachine:
    def __init__(self) -> None:
        self.state = FsmState.INGEST
        self.history: list[FsmState] = [FsmState.INGEST]

    def go(self, target: FsmState) -> FsmState:
        if target not in TRANSITIONS[self.state]:
            raise InvalidTransitionError(f"{self.state} -> {target} is not allowed")
        self.state = target
        self.history.append(target)
        return target
