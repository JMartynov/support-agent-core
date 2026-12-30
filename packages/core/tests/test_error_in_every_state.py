"""An error that no code expects, in every state of a run.

The states come from ``TRANSITIONS``. A new state that the run below does not reach makes its case
red: ``_Fault.raised`` stays 0. It then needs a ticket or a helpdesk that leads there, as
``RECONCILE`` has.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, Literal

import pytest
from core_testkit import Harness, rule_based, ticket
from saf_core.fsm.context import RunContext
from saf_core.fsm.states import TRANSITIONS, FsmState
from t12_testkit import Queue

S = FsmState
Moment = Literal["before", "after"]
OPEN_STATES = [state for state, targets in TRANSITIONS.items() if targets]
#: They run in a step of the pipeline; ``AUDIT_LOG`` closes the run and has its own test.
STEPS = [state for state in OPEN_STATES if state != S.AUDIT_LOG]
#: The ledger step of the note settles what was written: no second note, only the queue.
WRITING = (S.EXECUTE_WITH_LEDGER, S.RECONCILE)
#: Made up. The error quotes the ticket, so its text must stay out of logs and records.
QUOTED = "Zebra-Quill-7731"


class UnforeseenError(Exception):
    """No code of the project knows this class."""


class _Fault:
    """Raises in one state, before or after its work, as long as it is ``on``."""

    def __init__(self, h: Harness, state: FsmState, moment: Moment) -> None:
        self.on, self.raised = True, 0
        self._state, self._moment = state, moment
        self._enter = h.runner._enter
        h.runner._enter = self  # type: ignore[method-assign]

    async def __call__(
        self, ctx: RunContext, state: FsmState, step: Callable[[RunContext], Any]
    ) -> None:
        async def failing(run: RunContext) -> None:
            if self._moment == "after":
                result = step(run)
                if isinstance(result, Awaitable):
                    await result
            self.raised += 1
            raise UnforeseenError(f"cannot handle {QUOTED}")

        await self._enter(ctx, state, failing if self.on and state == self._state else step)


class _Posts:
    """Counts the notes that were sent to the helpdesk."""

    def __init__(self, h: Harness) -> None:
        self.count = 0
        self._post = h.adapter.add_internal_note
        h.adapter.add_internal_note = self  # type: ignore[method-assign]

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        self.count += 1
        return await self._post(*args, **kwargs)


def _harness(tmp_path: Path, faults: list[str] | None = None) -> tuple[Harness, Queue, _Posts]:
    tickets = [ticket("t1", "Export", f"The export of {QUOTED} stops at row 10.")]
    h, queue = Harness(tmp_path, tickets, llm=rule_based(), faults=faults or []), Queue()
    h.runner.human_queue = queue
    return h, queue, _Posts(h)


def _fails(h: Harness, event_id: str = "ev1") -> None:
    with pytest.raises(UnforeseenError):  # the host sees the defect itself
        h.run("t1", event_id)


def _last_run(h: Harness) -> dict[str, Any]:
    row = h.rows("SELECT * FROM workflow_runs ORDER BY rowid DESC LIMIT 1")[0]
    audits = "SELECT decision_type FROM audit_trail_decisions WHERE run_id = ?"
    return {**row, "audits": [a["decision_type"] for a in h.rows(audits, [row["run_id"]])]}


def _assert_closed(h: Harness, reason: str, audits: list[str]) -> None:
    run = _last_run(h)
    assert (run["fsm_state"], run["error_code"], run["audits"]) == ("DONE", reason, audits)
    assert run["finished_at"] is not None


def _assert_text_is_nowhere(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    """Neither in a log, a span nor a record of the run, its audit, its ledger step or memory."""
    formatter = logging.Formatter("%(name)s %(message)s")
    logs = "\n".join(formatter.format(record) for record in caplog.records)
    assert "run=" in logs and QUOTED not in logs
    assert QUOTED not in h.recorder.dump()
    tables = [r["name"] for r in h.rows("SELECT name FROM sqlite_master WHERE type = 'table'")]
    assert {"workflow_runs", "audit_trail_decisions"} <= set(tables)
    for table in tables:
        assert QUOTED not in str(h.rows(f'SELECT * FROM "{table}"')), table  # noqa: S608


@pytest.mark.parametrize("moment", ["before", "after"])
@pytest.mark.parametrize("state", STEPS)
def test_an_unexpected_error_ends_the_run_and_asks_a_person(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, state: FsmState, moment: Moment
) -> None:
    caplog.set_level(logging.DEBUG)
    # The outcome of the write is unknown: only then a run gets to RECONCILE.
    unknown = ["write_timeout_after_commit"] if state == S.RECONCILE else []
    h, queue, posts = _harness(tmp_path, unknown)
    fault = _Fault(h, state, moment)

    _fails(h)
    assert fault.raised == 1, f"the run did not reach {state}"
    _assert_closed(h, "INTERNAL_ERROR", ["FAILED"])
    assert [r.reason for r in queue.requests] == ["INTERNAL_ERROR"]

    has_note = (state, moment) not in ((S.INGEST, "before"), (S.EXECUTE_WITH_LEDGER, "before"))
    assert posts.count == len(h.notes("t1")) == int(has_note)
    if has_note:
        warning = "HITL_PAUSE" in h.notes("t1")[0]
        assert warning == (state not in WRITING), "while a note is written, only the queue is asked"

    # The same event and a new one: the same note and the same request. When the note was
    # settled before the error, such a run may find it and end well.
    settled = state in WRITING and moment == "after"
    for event_id in ("ev1", "ev2"):
        with suppress(UnforeseenError) if settled else pytest.raises(UnforeseenError):
            h.run("t1", event_id)
    assert posts.count == len(h.notes("t1")) == int(has_note)
    assert len({r.key for r in queue.requests}) == 1
    _assert_text_is_nowhere(h, caplog)


def test_an_unexpected_error_before_the_first_state(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The start reads what the helpdesk can do."""
    caplog.set_level(logging.DEBUG)
    h, queue, posts = _harness(tmp_path)
    h.runner._egress = None  # as in a new process: not read yet

    async def broken() -> Any:
        raise UnforeseenError(f"cannot handle {QUOTED}")

    h.adapter.get_capabilities = broken  # type: ignore[method-assign]
    _fails(h)
    _assert_closed(h, "INTERNAL_ERROR", ["FAILED"])
    assert [r.reason for r in queue.requests] == ["INTERNAL_ERROR"]
    assert posts.count == 0
    _assert_text_is_nowhere(h, caplog)


@pytest.mark.parametrize("earlier", [None, S.INVESTIGATE])
def test_a_run_whose_record_cannot_be_written_is_closed(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    earlier: FsmState | None,
) -> None:
    """``AUDIT_LOG``, after a good run and after an unexpected error."""
    caplog.set_level(logging.DEBUG)
    h, queue, posts = _harness(tmp_path)
    if earlier is not None:
        _Fault(h, earlier, "before")

    def broken(*_args: Any, **_values: Any) -> str:
        raise UnforeseenError(f"cannot store {QUOTED}")

    monkeypatch.setattr(h.runner.store, "audit", broken)
    _fails(h)
    _assert_closed(h, "AUDIT_WRITE_FAILED", [])
    assert posts.count == len(h.notes("t1")) == 1
    # A good run has its note; after an error a person still gets the ticket.
    assert len(queue.requests) == (0 if earlier is None else 1)
    _fails(h)
    assert posts.count == len(h.notes("t1")) == 1
    _assert_text_is_nowhere(h, caplog)
