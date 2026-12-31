"""The ``HumanQueue`` of an automatic run: it stores the case instead of only logging it.

A host sets it as ``AgentRunner.human_queue``. A file that cannot be written is logged and does not
change the result of the run; an unclear note is found by ``saf-cli health`` all the same.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

from ..fsm.runner import DEAD_LETTER_REASON
from ..reliability import AMBIGUOUS_WRITE_OUTCOME, HumanReviewRequest
from ..reliability.ledger import utc_clock
from ..reliability.reconciler import PARTIAL_FAILURE_REASON
from .store import CaseStore, NewCase

log = logging.getLogger(__name__)
_UNCLEAR_NOTE = (AMBIGUOUS_WRITE_OUTCOME, PARTIAL_FAILURE_REASON)


@dataclass
class StoredHumanQueue:
    store: CaseStore
    now: Callable[[], datetime] = utc_clock

    async def queue_for_human_approval(self, request: HumanReviewRequest) -> bool:
        if request.reason == DEAD_LETTER_REASON:
            return True  # health finds it by its run, which the request does not name
        if request.reason in _UNCLEAR_NOTE:  # the id and the reason that health gives it
            new = NewCase(request.correlation_id, request.ticket_id, "unclear_note")
            with _logged(request):
                self.store.open(new, "check", self.now())
                return True
            return False
        new = NewCase(_own_id(request), request.ticket_id, request.reason.lower())
        with _logged(request):
            self.store.open(new, "run", self.now())
            return True
        return False

    async def withdraw_human_review(self, request: HumanReviewRequest) -> None:
        unclear = request.reason in _UNCLEAR_NOTE
        with _logged(request):
            self.store.close(request.correlation_id if unclear else _own_id(request), self.now())


@contextmanager
def _logged(request: HumanReviewRequest) -> Iterator[None]:
    try:
        yield
    except sqlite3.Error as exc:
        log.error("case not stored: %s (%s)", request.reason, type(exc).__name__)


def _own_id(request: HumanReviewRequest) -> str:
    return f"ask-{request.key.idempotency_key[:24]}"
