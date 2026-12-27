"""Issue #57 (from the review of #61): when a run fails, one person request per ticket."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from core_testkit import AUTH, REF, Harness, rule_based, run_sync, ticket
from saf_adapter_sdk import (
    AdapterError,
    AuthError,
    NotFoundError,
    TransientNetworkError,
    ValidationAdapterError,
)
from saf_core.models import TicketEvent
from t12_testkit import Queue


class Broken:
    """Makes ``get_ticket_bundle`` fail while ``error`` is set."""

    def __init__(self, h: Harness) -> None:
        self.error: Exception | None = None
        self._read = h.adapter.get_ticket_bundle
        h.adapter.get_ticket_bundle = self  # type: ignore[method-assign]

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        if self.error is not None:
            raise self.error
        return await self._read(*args, **kwargs)


def _harness(tmp_path: Path) -> tuple[Harness, Queue, Broken]:
    tickets = [ticket(t, "Export", "The export stops at row 10.") for t in ("t1", "t2")]
    h, queue = Harness(tmp_path, tickets, llm=rule_based()), Queue()
    h.runner.human_queue = queue
    return h, queue, Broken(h)


def _runs(h: Harness, count: int, ticket_id: str = "t1", start: int = 0) -> None:
    for i in range(start, start + count):
        event = TicketEvent(event_id=f"ev{i}", ticket_id=ticket_id)
        run_sync(h.runner.run(event, AUTH, REF))


def test_unreadable_events_of_one_ticket_share_one_request(tmp_path: Path) -> None:
    h, queue, broken = _harness(tmp_path)
    broken.error = ValueError("bad data")
    _runs(h, 4)
    assert len(queue.requests) == 4 and len({r.key for r in queue.requests}) == 1
    _runs(h, 1, "t2")
    assert len({r.key for r in queue.requests}) == 2


@pytest.mark.parametrize("error", [ValidationAdapterError, NotFoundError])
def test_a_permanent_error_asks_a_person_after_three_failures(
    tmp_path: Path, error: type[AdapterError]
) -> None:
    h, queue, broken = _harness(tmp_path)
    broken.error = error("no")
    _runs(h, 2)
    assert queue.requests == []
    _runs(h, 2, start=2)
    assert [r.reason for r in queue.requests] == [error.__name__] * 2
    assert len({r.key for r in queue.requests}) == 1
    _runs(h, 3, "t2")
    assert len({r.key for r in queue.requests}) == 2


def test_refused_credentials_are_one_request_for_all_tickets(tmp_path: Path) -> None:
    h, queue, broken = _harness(tmp_path)
    broken.error = AuthError("no")
    _runs(h, 3)
    _runs(h, 3, "t2")
    assert len(queue.requests) == 6 and len({r.key for r in queue.requests}) == 1


def test_refused_credentials_are_reported_at_the_first_failure(tmp_path: Path) -> None:
    """Forty tickets with two failures each never reached three in a row, and nobody was asked."""
    h, queue, broken = _harness(tmp_path)
    broken.error = AuthError("no")
    _runs(h, 1)
    assert [r.reason for r in queue.requests] == ["AuthError"]


def test_a_mix_of_permanent_errors_asks_a_person(tmp_path: Path) -> None:
    class AdapterRefusal(ValidationAdapterError):
        """An adapter's own subclass is recorded under its own name."""

    h, queue, broken = _harness(tmp_path)
    for i, error in enumerate((NotFoundError("no"), AdapterRefusal("no"), NotFoundError("no"))):
        broken.error = error
        _runs(h, 1, start=i)
    assert len(queue.requests) == 1


def test_the_last_three_runs_count_not_the_first(tmp_path: Path) -> None:
    h, queue, broken = _harness(tmp_path)
    _runs(h, 1)
    broken.error = NotFoundError("no")
    _runs(h, 2, start=1)
    assert queue.requests == []
    _runs(h, 1, start=3)
    assert len(queue.requests) == 1


def test_a_success_starts_the_count_again(tmp_path: Path) -> None:
    h, queue, broken = _harness(tmp_path)
    broken.error = NotFoundError("no")
    _runs(h, 2)
    broken.error = None
    _runs(h, 1, start=2)
    broken.error = NotFoundError("no")
    _runs(h, 2, start=3)
    assert queue.requests == []


def test_a_passing_error_asks_nobody(tmp_path: Path) -> None:
    h, queue, broken = _harness(tmp_path)
    broken.error = TransientNetworkError("reset")
    _runs(h, 4)
    assert queue.requests == []


def test_a_lone_surrogate_does_not_stop_the_run(tmp_path: Path) -> None:
    h = Harness(tmp_path, [ticket("t1", "Export \ud800", "It stops \udfff here.")], rule_based())
    out = h.run("t1")
    assert out.outcome != "FAILED" and len(h.notes("t1")) == 1
