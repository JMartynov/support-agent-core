"""Steps and tools: one tool call holds several steps, and a step is one tool call."""

from __future__ import annotations

from typing import Any

import pytest
from saf_mcp_server import server, tools_ticket
from saf_testkit import steps
from saf_testkit.models import ToolCall, taken_apart

TICKET = {"ticket_id": "7"}


@pytest.mark.parametrize(
    ("step", "given", "tool", "sent"),
    [
        (steps.TIMES, TICKET, "read_ticket", {**TICKET, "parts": ["times"]}),
        (steps.COUNTS, {}, "find_tickets", {"count_by": "status"}),
        (steps.NEXT, {}, "find_tickets", {"sort": "next"}),
        (steps.FOUND, {"text": "x"}, "find_tickets", {"text": "x"}),
        (steps.FILE_TEXT, TICKET, "open_ticket_file", TICKET),
        (
            steps.HANDOVER,
            {**TICKET, "reason": "AMBIGUOUS"},
            "write_note",
            {**TICKET, "kind": "handover", "content": {"reason": "AMBIGUOUS"}},
        ),
    ],
)
def test_a_step_becomes_a_tool_call(
    step: str, given: dict[str, Any], tool: str, sent: dict[str, Any]
) -> None:
    assert steps.request(step, given) == (tool, sent)


def test_a_call_is_taken_apart_into_the_parts_that_were_answered() -> None:
    result = {
        "ticket_id": "7",
        "messages": {"a": 1},
        "times": None,
        "not_available": {"times": "X"},
    }
    found = steps.taken_apart("read_ticket", TICKET, result)
    assert found == [(steps.MESSAGES, TICKET, {"a": 1}), (steps.TIMES, TICKET, {"error": "X"})]
    call = ToolCall(id="1", name="read_ticket", input=TICKET, result=result)
    assert [(c.name, c.is_error) for c in taken_apart([call])] == [
        (steps.MESSAGES, False),
        (steps.TIMES, True),
    ]
    guide = steps.taken_apart("read_ticket", {**TICKET, "parts": ["guide"]}, {"guide": "Rules."})
    assert [(name, answer) for name, _, answer in guide] == [(steps.GUIDE, {"guide": "Rules."})]


def test_a_failed_call_counts_for_every_part_that_was_asked() -> None:
    asked = {**TICKET, "since": "t", "page": 2}
    names = [name for name, _, _ in steps.taken_apart("read_ticket", asked, None)]
    assert names == [steps.MESSAGES, steps.TIMES, steps.CUSTOMER, steps.STAGE, steps.HISTORY]


def test_a_file_is_opened_and_read_in_one_call() -> None:
    result = {"file": {"kind": "text"}, "content": {"lines": 3}}
    found = steps.taken_apart("open_ticket_file", TICKET, result)
    assert [name for name, _, _ in found] == [steps.FILE_INFO, steps.FILE_TEXT]


def test_the_steps_are_those_of_the_server() -> None:
    assert {f"{steps.READ}:{part}" for part in server.PART_TEXTS} == steps._READS
    assert {f"{steps.NOTE}:{kind}" for kind in server.KIND_TEXTS} == {
        steps.FREE_NOTE,
        steps.DRAFT,
        steps.HANDOVER,
        steps.SECOND_LEVEL,
        steps.ARTICLE,
    }
    assert set(steps.USUAL_PARTS) < set(tools_ticket.PARTS)


def test_a_made_up_answer_is_read_back_and_a_note_may_come_as_text() -> None:
    part = {"minutes": 4}
    assert steps.answer(steps.TIMES, steps.whole(steps.TIMES, part)) == part
    assert steps.whole(steps.TIMES, {"error": "x"}) == {"error": "x"}
    tool, sent = steps.request(steps.DRAFT, {"ticket_id": "1", "content": '{"draft": {}}'})
    assert (tool, sent["content"]) == ("write_note", '{"draft": {}}')
    _, more = steps.request(steps.HANDOVER, {"content": '{"summary": "s"}', "reason": "r"})
    assert more["content"] == {"summary": "s", "reason": "r"}
