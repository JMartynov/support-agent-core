"""The ``HumanQueue`` of an automatic run: it stores the case instead of only logging it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from ..fsm.runner import DEAD_LETTER_REASON
from ..reliability import AMBIGUOUS_WRITE_OUTCOME, HumanReviewRequest
from ..reliability.ledger import utc_clock
from ..reliability.reconciler import PARTIAL_FAILURE_REASON
from .store import CaseStore, NewCase

_UNCLEAR_NOTE = (AMBIGUOUS_WRITE_OUTCOME, PARTIAL_FAILURE_REASON)


@dataclass
class StoredHumanQueue:
    store: CaseStore
    now: Callable[[], datetime] = utc_clock

    async def queue_for_human_approval(self, request: HumanReviewRequest) -> None:
        if request.reason == DEAD_LETTER_REASON:
            return  # health finds it by its run, which the request does not name
        if request.reason in _UNCLEAR_NOTE:  # the id and the reason that health gives it
            new = NewCase(request.correlation_id, request.ticket_id, "unclear_note")
            self.store.open(new, "check", self.now())
            return
        new = NewCase(_own_id(request), request.ticket_id, request.reason.lower())
        self.store.open(new, "run", self.now())

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        unclear = request.reason in _UNCLEAR_NOTE
        self.store.close(request.correlation_id if unclear else _own_id(request), self.now())


def _own_id(request: HumanReviewRequest) -> str:
    return f"ask-{request.key.idempotency_key[:24]}"
