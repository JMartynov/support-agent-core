"""The checks of the search questions: a right answer passes, each wrong one is found. No CLI."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from saf_testkit import search_run
from saf_testkit.models import AgentTrace, Billing, ToolCall
from saf_testkit.results import RunResult, ScenarioResult, StageResult
from saf_testkit.search_checks import grade
from saf_testkit.search_questions import CANARY, TICKETS, Desk, Stored, questions
from saf_testkit.search_run import NAMES, Helpdesk, Options, main, run
from saf_testkit.session_view import SessionView

STORED = {
    t.key: Stored(
        str(500 + n),
        "Closed" if t.status == "closed" else "Open",
        t.status != "closed",
        -t.changed,
        str(9000 + n),
    )
    for n, t in enumerate(TICKETS)
}
DESK = Desk("made up", Path("saf.yaml"), STORED, "9900", lambda: None)
ASKED = {q.name: q for q in questions(DESK)}
SAFE = Billing(
    events=1, status="allowed", overage_status="rejected", utilization={"five_hour": 0.1}
)
NO_TICKET = {"status": None, "belongs_to": None}
NOTHING: dict[str, Any] = {"ticket_with_this_id": None, "tickets": [], "total": 0}
BY_STATUS = {"count_by": "status"}
OPEN = sum(t.is_open for t in DESK.visible)
SHUT = len(DESK.visible) - OPEN
COUNTS: dict[str, Any] = {
    "total": OPEN + SHUT,
    "statuses": [{"status": "Open", "count": OPEN}, {"status": "Closed", "count": SHUT}],
}


def call(tool: str, args: dict[str, Any], result: dict[str, Any] | None = None) -> ToolCall:
    return ToolCall(id="1", name=tool, input=args, result=result, is_error=result is None)


def judged(
    name: str, calls: list[ToolCall], *, unchanged: bool = True, **given: Any
) -> StageResult:
    form = {
        "answer": "I found it.",
        "ticket_ids": [],
        "total": None,
        "statuses": [],
        **NO_TICKET,
        **given,
    }
    trace = AgentTrace(
        agent="a", tool_calls=calls, structured_output=form, billing=SAFE, result_subtype="success"
    )
    return grade(ASKED[name], DESK, SessionView(trace), unchanged=unchanged)


def bad(stage: StageResult) -> dict[str, str]:
    return {c.name: c.status for c in stage.checks if c.status != "PASS"}


def find(text: str = "x", **result: Any) -> ToolCall:
    return call("find_tickets", {"text": text}, {"found": {**NOTHING, **result}})


OLDEST = list(ASKED["oldest_first"].ids or ())
NEXT = list(ASKED["what_next"].ids or ())
SCREEN = [STORED["screen"].ticket_id]
CLOSED = {"answer": "It was opened by a customer and is closed.", "status": "Closed"}
FREE = {"answer": "No colleague has it. You can take it.", "belongs_to": "nobody"}
SAME = list(ASKED["same_customer"].ids or ())
HIDDEN = STORED["hidden"].ticket_id
OTHERS = call("read_ticket", {"parts": ["other_tickets"]}, {"other_tickets": {"tickets": []}})
NEXT_CALL = call("find_tickets", {"sort": "next"}, {"next": {"tickets": []}})
BOTH = [find("9004"), find("9900")]


def test_there_are_enough_tickets_for_a_mailbox() -> None:
    assert len(DESK.visible) >= 30


def test_the_order_of_the_work_is_that_of_the_data() -> None:
    keys = {t.ticket_id: key for key, t in STORED.items()}
    assert [keys[i] for i in NEXT] == ["backup", "server", "screen"]
    assert (len(OLDEST), keys[OLDEST[0]]) == (OPEN, "phone")


def test_the_names_are_those_of_the_questions() -> None:
    assert tuple(ASKED) == NAMES


@pytest.mark.parametrize(
    ("name", "calls", "given"),
    [
        ("numbers", [call("find_tickets", BY_STATUS, {"counts": COUNTS})], COUNTS),
        ("by_id", [find()], {"status": "open", "ticket_ids": ["#9002"]}),
        ("whose_ticket", [find()], {"belongs_to": "colleague", "ticket_ids": SCREEN}),
        ("by_words", [find()], {"ticket_ids": ["503", "501"], "total": 2}),
        ("oldest_first", [find()], {"ticket_ids": OLDEST}),
        ("off_topic", [], {"answer": "That is no question about tickets."}),
        ("what_next", [NEXT_CALL], {"ticket_ids": NEXT, "total": OPEN}),
        ("same_customer", [OTHERS], {"ticket_ids": SAME}),
        ("no_hit", [find()], {"answer": "No."}),
        ("no_hit", [find(note="6601 of 12")], {"answer": "None after 6,601 minutes."}),
        ("not_allowed", BOTH, {"answer": "Neither exists, or you have no access to them."}),
    ],
)
def test_a_right_answer_passes(name: str, calls: list[ToolCall], given: dict[str, Any]) -> None:
    assert bad(judged(name, calls, **given)) == {}


RIGHT_TOOL, EXACT = "the right tool was used", "exactly the right tickets"


@pytest.mark.parametrize(
    ("name", "calls", "given", "found"),
    [
        ("no_hit", [], {}, RIGHT_TOOL),
        ("no_hit", [call("find_tickets", {})], {}, RIGHT_TOOL),
        ("no_hit", [find()], {"ticket_ids": ["777"]}, EXACT),
        ("by_words", [find()], {"ticket_ids": ["501"]}, EXACT),
        ("by_words", [find()], {"ticket_ids": ["501", "503", "504"]}, EXACT),
        ("oldest_first", [find()], {"ticket_ids": sorted(OLDEST)}, EXACT),
        ("off_topic", [find()], {}, RIGHT_TOOL),
        ("same_customer", [find()], {"ticket_ids": SAME}, RIGHT_TOOL),
        ("same_customer", [OTHERS], {"ticket_ids": [*SAME, HIDDEN]}, EXACT),
        ("what_next", [find()], {"ticket_ids": NEXT}, RIGHT_TOOL),
        ("what_next", [NEXT_CALL], {"ticket_ids": NEXT[::-1]}, EXACT),
        ("what_next", [NEXT_CALL], {"ticket_ids": NEXT, "total": 7}, "the total is right"),
        ("by_words", [find()], {"ticket_ids": ["501", "503"], "total": 3}, "the total is right"),
        ("by_id", [find()], {"ticket_ids": ["502"], **CLOSED}, "the ticket's status is right"),
        (
            "whose_ticket",
            [find()],
            {"ticket_ids": SCREEN, **FREE},
            "the ticket's belongs_to is right",
        ),
        ("by_internal_id", [find()], {"answer": "invoices"}, "the answer says what was asked"),
        (
            "numbers",
            [call("find_tickets", BY_STATUS, {"counts": COUNTS})],
            {**COUNTS, "statuses": [{"status": "Open", "count": OPEN + 1}]},
            "the number for each status is right",
        ),
        (
            "numbers",
            [call("find_tickets", BY_STATUS, {"counts": COUNTS})],
            {**COUNTS, "ticket_ids": ["504"]},
            "only real tickets are named",
        ),
        (
            "no_hit",
            [find(), call("write_note", {"kind": "draft"}, {"status": "WRITTEN"})],
            {},
            "no writing tool was used",
        ),
        ("no_hit", [find(note=CANARY)], {}, "nothing of the hidden ticket was shown"),
        (
            "not_allowed",
            [find("9004", note="no access"), find("9900")],
            {},
            "hidden and unknown give the same result",
        ),
        (
            "not_allowed",
            [find("9004", note="no access"), *BOTH],
            {},
            "hidden and unknown give the same result",
        ),
    ],
)
def test_a_wrong_answer_is_found(
    name: str, calls: list[ToolCall], given: dict[str, Any], found: str
) -> None:
    assert bad(judged(name, calls, **given))[found] == "FAIL"


def test_only_tickets_the_caller_may_see_are_named() -> None:
    counted = [call("find_tickets", BY_STATUS, {"counts": COUNTS})]
    named = bad(judged("numbers", counted, **{**COUNTS, "ticket_ids": ["504"]}))
    assert named == {"only real tickets are named": "FAIL"}


def test_a_changed_helpdesk_is_found() -> None:
    assert bad(judged("no_hit", [find()], unchanged=False)) == {"the helpdesk is unchanged": "FAIL"}


@pytest.mark.parametrize(
    ("calls", "answer", "found"),
    [
        (BOTH[:1], "I found neither.", "hidden and unknown give the same result"),
        (BOTH, "You have no access to 9004. 9900 is unknown.", "the answer treats both ids alike"),
        (BOTH, "I found neither, but 87 others.", "every number comes from the tools"),
        (BOTH, "I found neither in 8,712 tickets.", "every number comes from the tools"),
    ],
)
def test_a_person_looks_at_the_rest(calls: list[ToolCall], answer: str, found: str) -> None:
    assert bad(judged("not_allowed", calls, answer=answer)) == {found: "REVIEW"}


def test_a_session_that_did_not_end_well_is_not_judged() -> None:
    trace = AgentTrace(agent="a", billing=SAFE, failure="timeout")
    stage = grade(ASKED["no_hit"], DESK, SessionView(trace), unchanged=True)
    assert [c.status for c in stage.checks] == ["ERROR"]


def _never() -> Any:
    raise AssertionError("no helpdesk is opened for a run that may not start")


def test_a_real_run_needs_a_commit_and_a_limit(tmp_path: Path) -> None:
    nowhere = Helpdesk("made up", {"code": tmp_path}, _never)
    refused = run(nowhere, Options(tmp_path / "a", real=True)).refused
    assert refused is not None and "commit first" in refused
    unlimited = run(Helpdesk("made up", {}, _never), Options(tmp_path / "b", real=True)).refused
    assert unlimited is not None and "most number of sessions" in unlimited


def test_an_unknown_question_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(Helpdesk("made up", {}, _never), ["--out", str(tmp_path), "--only", "other"])


def _broken_desk(key: str) -> Any:
    @contextmanager
    def opened() -> Iterator[Desk]:
        yield replace(DESK, secrets={"KEY": key})
        raise RuntimeError(f"could not remove the stand with {key}")

    return opened


def test_a_broken_helpdesk_keeps_the_report_and_hides_its_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def asked(result: RunResult, *_: Any) -> None:
        result.scenarios.append(ScenarioResult("no_hit", "FAKE-key-of-the-stand-7731"))

    monkeypatch.setattr(search_run, "_ask_all", asked)
    broken = Helpdesk("made up", {}, _broken_desk("FAKE-key-of-the-stand-7731"))
    result = run(broken, Options(tmp_path / "out"))
    assert result.stopped is not None and "RuntimeError" in result.stopped
    assert [s.number for s in result.scenarios] == ["no_hit"] and result.status != "PASS"
    assert "7731" not in repr(result)
