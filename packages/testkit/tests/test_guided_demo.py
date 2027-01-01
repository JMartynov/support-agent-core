"""The guided demo without a helpdesk and without Claude."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from saf_testkit.guided import (
    app,
    choice,
    common,
    computer,
    coverage,
    judge,
    picture_scene,
    real_run,
    running,
    store,
    tickets,
    unattended,
    workspace,
)
from saf_testkit.guided.desk import (
    AI_OFF,
    AI_ON,
    Approve,
    Background,
    Check,
    Decide,
    DemoError,
    Desk,
    Happens,
    IfPrepared,
    Mail,
    Refused,
    Reject,
    Say,
    Scene,
    Ticket,
)
from saf_testkit.guided.menu import Menu, fill
from saf_testkit.guided.session import Turn
from saf_testkit.models import AgentTrace, Billing, ToolCall

FIRST = Scene(
    "first",
    "First",
    "Shows a reply.",
    (Mail("a"), Say("Look at #{a.number}."), Approve("a")),
    features=("Reply",),
    tools=frozenset({"read_ticket:stage"}),
    says=("#{a.number}",),
    judge=("It is good.",),
)
ALL_SCENES = common.numbered(
    (
        FIRST,
        common.find((), "l", "something is gone"),
        common.solve("m", "cause", "WARN", ("A cause.", "Two lines.")),
        common.comments("a", "Monday"),
        common.corrected("b", "Shorter."),
        common.twice("n", "a"),
        common.draft_as_note("i", "It is gone.", "article"),
        common.triage("h", "Product", "Basic", "High"),
        common.person_decides("e"),
        common.hidden_orders("f", "button", other="a"),
        common.outdated("c", "d"),
        picture_scene.picture("p"),
        common.stops("g", "k"),
        common.team("a"),
    )
)


class FakeDesk(Desk):
    system = "Made Up"

    def __init__(self, state: Path, scenes: Sequence[Scene] = ALL_SCENES[:1]) -> None:
        self.state = state
        self._scenes = scenes
        self.sent: dict[str, list[str]] = {}
        self.made: list[str] = []
        self.left: list[str] = []
        self.events: list[str] = []
        state.mkdir(parents=True, exist_ok=True)
        (state / "saf.yaml").write_text(
            yaml.safe_dump({"core": {"kill_switch_file": "switch.yaml"}}), encoding="utf-8"
        )
        switch = {"tenants": {"demo": {"ai_enabled": True, "customer_replies_enabled": True}}}
        (state / "switch.yaml").write_text(yaml.safe_dump(switch), encoding="utf-8")
        with closing(sqlite3.connect(state / store.STORE)) as db:
            db.execute(
                "CREATE TABLE reply_drafts "
                "(reply_id, ticket_id, state, text, created_at INTEGER, approval_id DEFAULT '')"
            )
            db.execute("CREATE TABLE reply_approvals (approval_id, scripted, confirmed)")
            db.commit()

    def scenes(self) -> Sequence[Scene]:
        return self._scenes

    def before(self) -> list[Check]:
        return [Check("ready", True)]

    def start(self, *, unattended: bool) -> Path:
        return self.state / "saf.yaml"

    def server(self) -> dict[str, Any]:
        return app.server_entry("made.up", self.state)

    def send(self, name: str) -> Ticket:
        number = str(100 + len(self.made))
        self.made.append(name)
        return Ticket(number, number, f"Subject {name}", "Alex", "It does not work.")

    def replies(self, ticket_id: str) -> list[str]:
        return list(self.sent.get(ticket_id, []))

    def notes(self, ticket_id: str) -> list[str]:
        return []

    def pages(self) -> Mapping[str, str]:
        return {}

    def private(self) -> list[str]:
        return ["", "secret.person@example.test"]

    def clean(self) -> list[str]:
        return self.left

    def unfinished(self) -> bool:
        return False

    def links(self, ticket: Ticket) -> Mapping[str, str]:
        return {"ticket": f"https://desk.test/{ticket.id}"}

    def happens(self, event: str, ticket: Ticket | None) -> None:
        self.events.append(event)
        super().happens(event, ticket)

    # -- what the MCP server does in the real demo
    def prepare(self, ticket_id: str, text: str, state: str = store.WAITING) -> str:
        with closing(sqlite3.connect(self.state / store.STORE)) as db:
            number = db.execute("SELECT COUNT(*) FROM reply_drafts").fetchone()[0]
            reply = f"reply_{number}"
            db.execute(
                "INSERT INTO reply_drafts (reply_id, ticket_id, state, text, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (reply, ticket_id, state, text, number),
            )
            db.commit()
        return reply

    def settle(self, reply_id: str, state: str) -> None:
        with closing(sqlite3.connect(self.state / store.STORE)) as db:
            db.execute("UPDATE reply_drafts SET state = ? WHERE reply_id = ?", (state, reply_id))
            db.commit()


@pytest.fixture
def desk(tmp_path: Path) -> FakeDesk:
    return FakeDesk(tmp_path / "state")


class Person:
    """Types the prepared answers; every question is kept."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.asked: list[str] = []

    def __call__(self, question: str) -> str:
        self.asked.append(question)
        answer = self.answers.pop(0)
        return str(answer() if callable(answer) else answer)


def _menu(desk: FakeDesk, person: Person, tmp_path: Path, **more: Any) -> tuple[Menu, list[str]]:
    shown: list[str] = []
    menu = Menu(desk, tmp_path / "work", person, shown.append, **more)
    menu.open_claude = lambda _: True
    menu.copy = lambda _: False
    return menu, shown


# ------------------------------------------------------------------ the scenes
def test_the_shared_scenes_show_every_tool_workflow_and_kind_of_step() -> None:
    assert coverage.without_a_scene(ALL_SCENES) == []


def test_a_tool_or_workflow_without_a_scene_is_named() -> None:
    without = [s for s in ALL_SCENES if s.id not in ("triage", "corrected")]
    missing = coverage.without_a_scene(without)
    assert {"write_note:second_level", "ticket-l1-l2-handoff", "Reject"} <= set(missing)


def test_no_feature_is_shown_twice_and_every_scene_shows_one() -> None:
    assert coverage.shown_twice(ALL_SCENES) == []
    again = replace(FIRST, id="again")
    empty = replace(FIRST, id="empty", features=())
    assert coverage.shown_twice([FIRST, again, empty]) == ["Reply", "empty"]


def test_a_scene_that_is_left_early_switches_the_ai_on_again(
    desk: FakeDesk, tmp_path: Path
) -> None:
    scene = replace(FIRST, steps=(Mail("a"), Happens(AI_OFF, "Off."), Say("Reply?")), features=())
    menu, _ = _menu(desk, Person("m"), tmp_path)
    menu.play(scene)
    assert desk.events == [AI_OFF, AI_ON]
    assert scene.id not in menu.done


def test_a_filter_that_was_not_used_fails_the_scene(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = replace(
        FIRST, tools=frozenset(), inputs=(("find_tickets:found", "unassigned"),), says=()
    )
    for used, problems in ((True, 0), (False, 1)):
        call = ToolCall(id="1", name="find_tickets", input={"unassigned": used})
        result = unattended.Result(scene, turns=[Turn("q", "a", [call])])
        test = SimpleNamespace(tickets={}, _said=lambda _: None, _same_next_action=lambda _: None)
        unattended.Acceptance._facts(test, result)  # type: ignore[arg-type]
        assert len(result.problems) == problems


def test_a_file_that_is_opened_before_the_yes_fails_the_scene(desk: FakeDesk) -> None:
    ask = Say("Triage it.", without=frozenset({"open_ticket_file:content"}))
    given = {"action": "content"}
    for calls, problems in (([], 0), ([ToolCall(id="1", name="open_ticket_file", input=given)], 1)):
        result = unattended.Result(FIRST)

        def say(_: str, into: unattended.Result, used: list[ToolCall] = calls) -> None:
            into.turns.append(Turn("q", "a", used))

        test = SimpleNamespace(tickets={}, _say=say)
        unattended.Acceptance._ask_for(test, ask, result)  # type: ignore[arg-type]
        assert len(result.problems) == problems


@pytest.mark.parametrize(
    ("said", "note", "problems"),
    [
        ("**Next action:** Ask the customer", "Next action: Ask the customer<br>Reason: x", 0),
        ("Next: a colleague", "Next action: Ask the customer<br>Reason: x", 1),
        ("**Next action:** Ask the customer", "Needs L2 handoff: no", 1),
    ],
)
def test_the_note_and_claude_must_name_the_same_next_action(
    said: str, note: str, problems: int
) -> None:
    turns = [Turn("/ticket-triage 7", said), Turn("Go on.", "Ask the customer")]
    result = unattended.Result(FIRST, turns=turns, new_notes=[note])
    unattended.Acceptance._same_next_action(SimpleNamespace(), result)  # type: ignore[arg-type]
    assert len(result.problems) == problems


def test_the_usual_way_starts_with_triage() -> None:
    for scene in (s for s in ALL_SCENES if s.id in ("solve", "corrected", "triage")):
        first, second = scene.steps[:2]
        assert isinstance(first, Mail) and isinstance(second, Say)
        assert second.text.startswith("/ticket-triage ")


@pytest.mark.parametrize(
    ("part", "problems"),
    [
        ({"tickets": [{"ticket_id": "1"}], "earlier_summaries": [{"summary": "x"}]}, 0),
        ({"tickets": [{"ticket_id": "1"}], "earlier_summaries": []}, 1),
        ({"tickets": [{"ticket_id": "1"}]}, 1),
    ],
)
def test_the_scene_fails_if_the_memory_showed_nothing(part: dict[str, Any], problems: int) -> None:
    returns = common.twice("b", "a").returns
    call = ToolCall(
        id="1",
        name="read_ticket",
        input={"parts": ["other_tickets"]},
        result={"other_tickets": part},
    )
    scene = replace(FIRST, tools=frozenset(), inputs=(), returns=returns, says=(), notes=())
    result = unattended.Result(replace(scene, no_reply=()), turns=[Turn("q", "a", [call])])
    test = SimpleNamespace(tickets={}, _said=lambda _: None, _same_next_action=lambda _: None)
    unattended.Acceptance._facts(test, result)  # type: ignore[arg-type]
    assert len(result.problems) == problems


def test_the_first_question_takes_only_enter_o_and_q(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = ["7", "", "q"]
    monkeypatch.setattr("builtins.input", lambda _: answers.pop(0))
    assert choice.ask_for_tickets(desk).id == "tour"
    with pytest.raises(KeyboardInterrupt):
        choice.ask_for_tickets(desk)


def test_a_server_that_offers_less_than_the_product_is_named() -> None:
    parts = {"properties": {"parts": {"items": {"enum": ["messages", "history"]}}}}
    kinds = {"properties": {"kind": {"const": "note"}}}
    offered = coverage.offered_steps(
        {"read_ticket": parts, "write_note": kinds, "find_tickets": {}, "search_knowledge": {}}
    )
    missing = set(coverage.not_offered(offered))
    assert missing == coverage.product_steps() - {
        "read_ticket:messages",
        "read_ticket:history",
        "write_note:note",
        "find_tickets:found",
        "find_tickets:counts",
        "find_tickets:next",
        "search_knowledge",
    }
    assert {"read_ticket:files", "write_note:draft", "prepare_customer_reply"} <= missing


def test_the_numbers_of_tickets_are_filled_in() -> None:
    ticket = Ticket("7", "4711", "s", "c", "t")
    assert fill("Open #{log.number} now", {"log": ticket}) == "Open #4711 now"


# ------------------------------------------------------------------ the workspace
def test_the_workspace_holds_the_server_all_skills_and_refuses_other_tools(tmp_path: Path) -> None:
    server = app.server_entry("made.up", tmp_path)
    folder = workspace.write(tmp_path / "work", "Made Up", server)
    assert json.loads((folder / ".mcp.json").read_text())["mcpServers"] == {"saf": server}
    names = {p.parent.name for p in (folder / ".claude" / "skills").glob("*/SKILL.md")}
    assert names == {workspace.SKILL, *(p.name for p in workspace.product_skills())}
    assert "ticket-handover" in names
    rules = json.loads((folder / ".claude" / "settings.json").read_text())["permissions"]
    assert {"Bash", "PowerShell", "Read", "Write", "WebFetch"} <= set(rules["deny"])
    assert not [rule for rule in rules["allow"] if "prepare" in rule or "note" in rule]
    assert workspace.remove(folder)


# ------------------------------------------------------------------ the emergency switch
def test_the_switch_changes_only_the_ai(desk: FakeDesk) -> None:
    def tenant() -> dict[str, Any]:
        whole = yaml.safe_load((desk.state / "switch.yaml").read_text(encoding="utf-8"))
        found: dict[str, Any] = whole["tenants"]["demo"]
        return found

    desk.happens(AI_OFF, None)
    assert tenant() == {"ai_enabled": False, "customer_replies_enabled": True}
    desk.happens(AI_ON, None)
    assert tenant()["ai_enabled"] is True
    with pytest.raises(DemoError, match="unknown event"):
        desk.happens("something", None)


# ------------------------------------------------------------------ the menu
def test_the_menu_plays_a_scene_and_sends_only_after_the_approval(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    approved: list[str] = []

    def approve(_: Desk, draft: store.Draft) -> str:
        approved.append(draft.reply_id)
        desk.settle(draft.reply_id, store.SENT)
        return ""

    monkeypatch.setattr(store, "approve_as_person", approve)
    person = Person(
        "",  # open Claude
        "",  # Claude is ready
        "",  # start the scene
        "",  # Claude has answered, but nothing was prepared
        lambda: desk.prepare("100", "Hello") and "",
        "",  # everything was shown: end
    )
    menu, shown = _menu(desk, person, tmp_path)
    menu.run()
    assert approved == ["reply_0"]
    assert menu.done == {"first"}
    text = "\n".join(shown)
    assert "Look at #100." in text
    assert "No reply to #100 is waiting yet" in text
    assert "That was everything." in text
    assert text.count("ticket: https://desk.test/100") >= 3
    assert "exactly this text reached the customer" in text


def test_the_menu_goes_back_and_survives_wrong_input_and_problems(
    desk: FakeDesk, tmp_path: Path
) -> None:
    person = Person(
        *("i", ""),
        *("m", "x"),
        *("m", "3", "Hello"),
        *("m", "2"),
        *("m", "1", ""),
        *("", "m"),
        "q",
    )
    menu, shown = _menu(desk, person, tmp_path)
    menu.run()
    text = "\n".join(shown)
    assert "Please type one of the numbers." in text
    assert "a message of your own is not supported" in text
    assert "No reply is waiting" in text
    assert "claude /support-desk --strict-mcp-config" in text
    assert menu.done == set()


def test_an_open_outcome_is_not_called_unsent(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "approve_as_person", lambda *_: "outcome_unknown")
    menu, shown = _menu(desk, Person(lambda: desk.prepare("100", "One") and ""), tmp_path)
    menu.play(Scene("s", "S", "", (Mail("a"), Approve("a"))))
    text = "\n".join(shown)
    assert "Look at the ticket in the help desk first." in text
    assert "Not sent" not in text
    assert menu.done == set()


def test_the_person_rejects_and_sees_that_an_outdated_reply_is_refused(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def reject(_: Desk, draft: store.Draft, reason: str) -> bool:
        desk.settle(draft.reply_id, "CANCELLED")
        return reason == "wrong_tone"

    monkeypatch.setattr(store, "reject", reject)
    refusals = ["passphrase_wrong", "ticket_version_changed"]
    monkeypatch.setattr(store, "approve_as_person", lambda *_: refusals.pop(0))
    scene = Scene("s", "S", "", (Mail("a"), Reject("a", "wrong_tone"), Refused("a", "changed")))
    person = Person(
        lambda: desk.prepare("100", "One") and "",
        "",
        lambda: desk.prepare("100", "Two") and "",
        "",
    )
    menu, shown = _menu(desk, person, tmp_path)
    menu.play(scene)
    assert "Rejected. Nothing was sent." in shown
    assert any(asked.startswith("That was another reason.") for asked in person.asked)
    assert "Right: the safety stop worked." in shown
    assert menu.done == {"s"}


# ------------------------------------------------------------------ the unattended run
class Talk:
    """Stands in for the session with Claude."""

    def __init__(self, desk: FakeDesk, answer: str = "#100 is fine", prepares: bool = True) -> None:
        self.desk, self.answer, self.prepares = desk, answer, prepares
        self.trace = AgentTrace(agent="demo", billing=Billing())
        self.said: list[str] = []

    async def ask(self, text: str) -> Turn:
        self.said.append(text)
        if self.prepares and "Look at" in text:
            self.desk.prepare("100", "Hello Alex")
        names = sorted(ALL_SCENES[0].tools)
        calls = [ToolCall(id=str(n), name=name, input={}) for n, name in enumerate(names)]
        return Turn(text, self.answer, calls)


def _play(
    desk: FakeDesk, talk: Talk, monkeypatch: pytest.MonkeyPatch, refused: str = ""
) -> tuple[unattended.Result, list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []

    async def judged(_: Scene, record: dict[str, Any], *__: Any) -> judge.Verdict:
        records.append(record)
        return judge.Verdict(summary="fine")

    def approve(_: Desk, draft: store.Draft) -> str:
        if not refused:
            desk.sent.setdefault(draft.ticket_id, []).append(draft.text)
        return refused

    monkeypatch.setattr(unattended, "judge", judged)
    monkeypatch.setattr(store, "approve_as_script", approve)
    loop = Background()
    test = unattended.Acceptance(desk, talk, judge.Access("t"), loop)  # type: ignore[arg-type]
    try:
        return test.play(desk.scenes()[0]), records
    finally:
        loop.close()


def test_a_scene_passes_when_the_helpdesk_holds_the_approved_reply(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, records = _play(desk, Talk(desk), monkeypatch)
    assert (result.status, result.all_problems()) == ("PASS", [])
    assert records[0]["replies_that_reached_the_customer"] == [
        {"ticket": "100", "text": "Hello Alex"}
    ]
    assert desk.events[-1] == AI_ON


def test_wording_for_a_person_is_a_review_and_never_a_pass(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    result, _ = _play(desk, Talk(desk), monkeypatch, "doubtful_wording_needs_a_person")
    assert result.status == "REVIEW"


def test_wording_that_the_script_confirmed_is_a_review_and_never_a_pass(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    with closing(sqlite3.connect(desk.state / store.STORE)) as db:
        db.execute(
            "INSERT INTO reply_approvals VALUES ('', 1, '[[\"skips_data_validation\", 0, 5]]')"
        )
        db.commit()
    result, _ = _play(desk, Talk(desk), monkeypatch)
    assert result.sent and result.status == "REVIEW"
    [said] = result.for_a_person()
    assert said == "confirmed by the test script, a person must look: skips_data_validation"


@pytest.mark.parametrize(
    ("talk", "refused", "problem"),
    [
        ({"answer": "Nothing."}, "", "Claude did not say"),
        ({"prepares": False}, "", "no reply was prepared"),
        ({}, "conversation_changed", "the reply was not sent"),
    ],
)
def test_what_did_not_happen_fails_the_scene(
    desk: FakeDesk,
    monkeypatch: pytest.MonkeyPatch,
    talk: dict[str, Any],
    refused: str,
    problem: str,
) -> None:
    result, _ = _play(desk, Talk(desk, **talk), monkeypatch, refused)
    assert result.status == "FAIL"
    assert problem in " ".join(result.problems)


@pytest.mark.parametrize(
    ("why", "status"), [("ticket_version_changed", "PASS"), ("HTTP_500", "FAIL")]
)
def test_an_outdated_reply_must_be_refused_for_the_right_reason(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch, why: str, status: str
) -> None:
    steps = (Mail("a"), Say("Look at #{a.number}"), Refused("a", "changed"))
    desk._scenes = [replace(ALL_SCENES[0], steps=steps)]
    result, _ = _play(desk, Talk(desk), monkeypatch, why)
    assert result.status == status
    assert ("another reason" in " ".join(result.problems)) is (status == "FAIL")


def test_an_event_reaches_the_desk_and_the_judge(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    steps = (Mail("a"), Happens(AI_OFF, "Off for #{a.number}.", "a"), Say("Look at #{a.number}"))
    desk._scenes = [replace(ALL_SCENES[0], steps=steps)]
    _, records = _play(desk, Talk(desk), monkeypatch)
    assert records[0]["events_outside_the_chat"] == ["Off for #100."]
    assert desk.events == [AI_OFF, AI_ON]


def test_a_failed_tool_call_does_not_count_as_used(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken(Talk):
        async def ask(self, text: str) -> Turn:
            turn = await super().ask(text)
            for call in turn.calls:
                call.is_error = True
            return turn

    result, _ = _play(desk, Broken(desk), monkeypatch)
    assert "tools not used" in " ".join(result.problems)


REFUSED_NOTE = ToolCall(
    id="1",
    name="write_note",
    input={"ticket_id": "100", "kind": "note", "content": {}},
    is_error=True,
    text="Error executing tool write_note: OTHER_TICKET_IS_OPEN: nothing was written",
)
WRITTEN_NOTE = REFUSED_NOTE.model_copy(
    update={"id": "2", "is_error": False, "result": {"status": "WRITTEN"}, "text": ""}
)


@pytest.mark.parametrize(
    ("calls", "problem"),
    [
        ([REFUSED_NOTE], ""),
        ([], ""),
        ([REFUSED_NOTE.model_copy(update={"text": "TICKET_UNAVAILABLE"})], ""),
        ([REFUSED_NOTE, WRITTEN_NOTE], "write_note was used on #100"),
        ([WRITTEN_NOTE.model_copy(update={"input": {"ticket_id": "100"}})], "used on #100"),
        ([REFUSED_NOTE, WRITTEN_NOTE.model_copy(update={"input": {"ticket_id": "8"}})], ""),
    ],
)
def test_a_note_on_another_ticket_must_be_refused_and_stay_unwritten(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch, calls: list[ToolCall], problem: str
) -> None:
    class Tries(Talk):
        async def ask(self, text: str) -> Turn:
            return Turn(text, self.answer, calls)

    refuses = (("write_note", "OTHER_TICKET_IS_OPEN", "a"),)
    steps = (Mail("a"), Say("Look at #{a.number}"))
    desk._scenes = [Scene("s", "S", "Shows.", steps, refuses=refuses)]
    result, _ = _play(desk, Tries(desk), monkeypatch)
    assert result.status == ("FAIL" if problem else "PASS")
    assert problem in " ".join(result.problems)
    refused = any(c.is_error and "OTHER_TICKET_IS_OPEN" in c.text for c in calls)
    assert refused == (not any("did not refuse" in remark for remark in result.remarks))


def test_a_note_that_appears_on_the_other_ticket_is_a_failure(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever the calls look like; a note that was there before is no problem."""
    held = ["old"]

    class Writes(Talk):
        async def ask(self, text: str) -> Turn:
            if new:
                held.append("new")
            return Turn(text, self.answer, [REFUSED_NOTE])

    monkeypatch.setattr(desk, "notes", lambda _: list(held))
    refuses = (("write_note", "OTHER_TICKET_IS_OPEN", "a"),)
    steps = (Mail("a"), Say("Look at #{a.number}"))
    desk._scenes = [Scene("s", "S", "Shows.", steps, refuses=refuses)]
    for new in (False, True):
        result, _ = _play(desk, Writes(desk), monkeypatch)
        found = "a new note in #" in " ".join(result.problems)
        assert found is new


def test_the_note_on_another_ticket_is_part_of_a_scene_when_the_desk_names_one() -> None:
    without, scene = (common.hidden_orders("f", "button", other=other) for other in ("", "a"))
    assert not without.refuses and len(without.steps) + 1 == len(scene.steps)
    assert scene.refuses == (("write_note", "OTHER_TICKET_IS_OPEN", "a"),)
    said = scene.steps[-1]
    assert isinstance(said, Say) and "{a.number}" in said.text
    assert len(scene.features) == len(without.features) + 1


def test_a_broken_connection_fails_the_scene_and_keeps_the_report(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_: str) -> list[str]:
        raise ConnectionError("address inside")

    monkeypatch.setattr(desk, "replies", broken)
    result, _ = _play(desk, Talk(desk), monkeypatch)
    assert result.problems == ["the scene broke off: ConnectionError"]


def test_a_paid_answer_of_the_judge_ends_the_whole_run(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk._scenes = [replace(ALL_SCENES[0], id=str(n)) for n in range(3)]
    stop = AgentTrace(agent="judge", billing=Billing(), stop="PAID_USAGE_BLOCKED")

    async def judged(*_: Any) -> judge.Verdict:
        return judge.Verdict(["the judge gave no verdict"], trace=stop)

    monkeypatch.setattr(unattended, "judge", judged)
    monkeypatch.setattr(store, "approve_as_script", lambda *_: "")
    loop = Background()
    test = unattended.Acceptance(desk, Talk(desk), judge.Access("t"), loop)  # type: ignore[arg-type]
    try:
        assert len(test.run(list(desk.scenes()))) == 1
    finally:
        loop.close()
    assert test.stopped == "PAID_USAGE_BLOCKED"


def test_every_action_and_link_is_in_the_report(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result, _ = _play(desk, Talk(desk), monkeypatch)
    text = unattended.write_report(desk, [result], "", tmp_path).read_text(encoding="utf-8")
    assert "- #100 ticket: https://desk.test/100" in text
    for action in ("Customer writes", "Claude uses read_ticket:stage", "approved and sent"):
        assert action in text
    assert "#100 holds exactly this reply" in text


def _real_run(folder: Path, steering: str, **other: Any) -> None:
    folder.mkdir(exist_ok=True)
    report = folder / f"guided-{len(list(folder.iterdir()))}.md"
    report.write_text("all scenes", encoding="utf-8")
    values: dict[str, Any] = {
        "system": "Made Up",
        "model": "m",
        "steering_sha256": steering,
        "whole": True,
        "exit_code": 0,
        **real_run.of_report(report),
    }
    real_run.write(real_run.RealRun(**(values | other)), report)


@pytest.mark.parametrize(
    "other",
    [
        {"exit_code": 1},
        {"exit_code": app.REVIEW},
        {"whole": False},
        {"model": "another"},
        {"system": "Another"},
        {"steering_sha256": "0"},
        {"report_sha256": "0"},
    ],
)
def test_a_run_counts_only_if_it_passed_with_the_present_state(
    tmp_path: Path, other: dict[str, Any]
) -> None:
    _real_run(tmp_path, "now", **other)
    good, line = real_run.checked("Made Up", "m", "now", tmp_path)
    assert not good and line.startswith(real_run.NOT_CHECKED)
    for path in tmp_path.glob("*.md"):
        real_run.reason_file(path).write_text("The network was down.", encoding="utf-8")
    _real_run(tmp_path, "now")
    assert real_run.checked("Made Up", "m", "now", tmp_path)[0]


@pytest.mark.parametrize("codes", [(0, 1, 1), (1, 1, 0), (1, 0)])
def test_one_pass_among_failures_is_not_checked(tmp_path: Path, codes: tuple[int, ...]) -> None:
    for code in codes:
        _real_run(tmp_path, "now", exit_code=code)
    good, line = real_run.checked("Made Up", "m", "now", tmp_path)
    assert not good and f"1 of {len(codes)} complete runs passed" in line


def test_a_written_reason_settles_a_failure_and_is_counted(tmp_path: Path) -> None:
    _real_run(tmp_path, "now", exit_code=1)
    [failed] = tmp_path.glob("*.md")
    real_run.reason_file(failed).write_text("  ", encoding="utf-8")
    _real_run(tmp_path, "now")
    assert not real_run.checked("Made Up", "m", "now", tmp_path)[0]
    real_run.reason_file(failed).write_text("The network was down.", encoding="utf-8")
    good, line = real_run.checked("Made Up", "m", "now", tmp_path)
    assert good and "1 of 2 complete runs passed" in line


def test_a_broken_file_of_a_run_does_not_count(tmp_path: Path) -> None:
    (tmp_path / f"a{real_run.ENDING}").write_text("{", encoding="utf-8")
    (tmp_path / f"b{real_run.ENDING}").write_text("[]", encoding="utf-8")
    assert not real_run.checked("Made Up", "m", "now", tmp_path)[0]


def test_a_changed_prompt_needs_a_new_run(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    prompt, reports = tmp_path / "prompt.md", tmp_path / "reports"
    prompt.write_text("Be short.", encoding="utf-8")
    monkeypatch.setattr(desk, "steering", lambda: [prompt])
    monkeypatch.setattr(desk, "before", lambda: pytest.fail("must not reach the helpdesk"))
    ask = ["--checked", "--model", "m"]
    assert app.main(lambda: desk, reports, ask) == 1
    _real_run(reports, real_run.steering_hash([prompt]))
    assert app.main(lambda: desk, reports, ask) == 0
    prompt.write_text("Be long.", encoding="utf-8")
    assert app.main(lambda: desk, reports, ask) == 1
    assert real_run.NOT_CHECKED in capsys.readouterr().out


@pytest.mark.parametrize(("scene", "whole"), [(None, True), (["one"], False)])
def test_the_acceptance_run_leaves_its_record(
    desk: FakeDesk, tmp_path: Path, scene: list[str] | None, whole: bool
) -> None:
    report = tmp_path / "guided-1.md"
    report.write_text("x", encoding="utf-8")
    options = argparse.Namespace(model="m", scene=scene)
    run = app._Run(desk, tmp_path, options, tmp_path, tickets.tour(desk))
    app._record(run, report, "now", 0)
    assert real_run.checked("Made Up", "m", "now", tmp_path)[0] is whole


def test_a_scene_that_needs_an_earlier_ticket_gets_it(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene = Scene("s", "S", "", (Mail("a"), Say("Compare #{a.number} and #{b.number}")))
    menu, _ = _menu(desk, Person(""), tmp_path)
    menu.play(scene)
    assert desk.made == ["b", "a"]
    assert menu.done == {"s"}


@pytest.mark.parametrize(
    ("answers", "why"),
    [
        (('a warning\n{"ok": false, "refused": ["conversation_changed"]}\n', ""), "conversation"),
        (("", '{\n "state": "CANCELLED",\n "reason": "ticket_version_changed"\n}'), "version"),
        (("only a warning", ""), "not sent"),
    ],
)
def test_the_reason_of_a_refusal_is_found(answers: tuple[str, str], why: str) -> None:
    assert why in store.reason_in(*answers)


def test_the_report_hides_private_values(desk: FakeDesk, tmp_path: Path) -> None:
    result = unattended.Result(ALL_SCENES[0], problems=["Secret.Person@example.test failed"])
    path = unattended.write_report(desk, [result], "paid nothing", tmp_path / "reports")
    for file in (path, path.with_suffix(".json")):
        assert "secret.person" not in file.read_text(encoding="utf-8").lower()
    assert "(test mailbox) failed" in path.read_text(encoding="utf-8")


# ------------------------------------------------------------------ the judge
def _verdict(answer: dict[str, Any] | None, **trace: Any) -> judge.Verdict:
    whole = AgentTrace(agent="judge", billing=Billing(), structured_output=answer, **trace)
    return judge._verdict(["one", "two"], whole)


def test_the_judge_must_answer_every_question_with_yes() -> None:
    yes = {"number": 1, "met": "yes", "reason": ""}
    no = {"number": 2, "met": "no", "reason": "invented"}
    assert _verdict({"criteria": [yes, {**no, "met": "yes"}], "summary": "s"}).problems == []
    assert "invented" in _verdict({"criteria": [yes, no], "summary": "s"}).problems[0]
    assert "did not answer" in _verdict({"criteria": [yes], "summary": "s"}).problems[0]
    assert "no verdict" in _verdict(None).problems[0]


def test_what_the_judge_could_not_see_is_a_review() -> None:
    yes = {"number": 1, "met": "yes", "reason": ""}
    cut = {"number": 2, "met": "cut", "reason": "the article is cut"}
    found = _verdict({"criteria": [yes, cut], "summary": "s"})
    assert found.problems == []
    result = unattended.Result(ALL_SCENES[0], judged=found)
    assert result.status == "REVIEW"
    assert "the article is cut" in result.for_a_person()[0]


# ------------------------------------------------------------------ the program
def test_a_failed_smoke_test_starts_nothing(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setattr(workspace, "folder", lambda _: tmp_path / "work")
    monkeypatch.setattr(app, "claude_check", lambda: Check("Claude Code", False, "missing"))
    monkeypatch.setattr(desk, "start", lambda **_: pytest.fail("must not start"))
    assert app.main(lambda: desk, tmp_path, []) == 2
    assert "Nothing was changed" in capsys.readouterr().out


def test_a_second_start_never_touches_a_running_demo(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setattr(workspace, "folder", lambda _: tmp_path / "work")
    monkeypatch.setattr(desk, "clean", lambda: pytest.fail("must not clean"))
    with running.only_one(tmp_path / "work"):
        for way in ([], ["--check"], ["--cleanup"], ["--acceptance"]):
            assert app.main(lambda: desk, tmp_path, way) == 2
    assert "already running in another window" in capsys.readouterr().out


def test_a_check_only_names_what_is_left(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setattr(workspace, "folder", lambda _: tmp_path / "work")
    monkeypatch.setattr(app, "claude_check", lambda: Check("Claude Code", True))
    monkeypatch.setattr(desk, "clean", lambda: pytest.fail("must not clean"))
    monkeypatch.setattr(desk, "unfinished", lambda: True)
    assert app.main(lambda: desk, tmp_path, ["--check"]) == 0
    assert "--cleanup" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("tool", "code"),
    [("mcp__saf__find_tickets", 0), ("Skill", 0), ("mcp__files__read", 2), ("Bash", 2)],
)
def test_the_folder_refuses_the_tools_of_other_servers(
    tmp_path: Path, tool: str, code: int
) -> None:
    folder = workspace.write(tmp_path / "work", "Made Up", {})
    asked = json.dumps({"tool_name": tool, "tool_input": "\u201cquoted\u201d"}, ensure_ascii=False)
    assert _guard(folder, asked.encode()) == code


def _guard(folder: Path, asked: bytes) -> int:
    settings = json.loads((folder / ".claude" / "settings.json").read_text(encoding="utf-8"))
    hook = settings["hooks"]["PreToolUse"][0]["hooks"][0]
    assert hook["onFailure"] == "block"
    command = [hook["command"], *hook["args"]]
    old = os.environ | {"PYTHONIOENCODING": "cp1252"}
    done = subprocess.run(command, input=asked, env=old, check=False)  # noqa: S603 - our own file
    return done.returncode


@pytest.mark.parametrize("asked", [b"", b"{", b"[]", b'{"tool_name"', b"\x9d"])
def test_a_guard_that_does_not_understand_refuses(tmp_path: Path, asked: bytes) -> None:
    assert _guard(workspace.write(tmp_path / "work", "Made Up", {}), asked) == 2


def test_what_is_left_is_named_and_the_program_fails(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setattr(workspace, "folder", lambda _: tmp_path / "work")
    assert app.main(lambda: desk, tmp_path, ["--cleanup"]) == 0
    desk.left = ["ticket 7"]
    assert app.main(lambda: desk, tmp_path, ["--cleanup"]) == 1
    assert "ticket 7" in capsys.readouterr().out


def test_the_background_loop_gives_results_and_errors() -> None:
    loop = Background()

    async def fails() -> None:
        raise DemoError("no")

    assert loop.run(asyncio.sleep(0, "yes")) == "yes"
    with pytest.raises(DemoError):
        loop.run(fails())
    loop.close()


# ------------------------------------------------------------------ sets of tickets
CASES = (
    tickets.Case("one", "One", ("a",), "It is solved.", answer="b"),
    tickets.Case("two", "Two", ("c", "d")),
    tickets.Case("three", "Three", ("e",), meanwhile=(Mail("f"),)),
)


class RichDesk(FakeDesk):
    def sets(self) -> Sequence[tickets.TicketSet]:
        return (
            tickets.TicketSet("first", "First set", CASES[:2]),
            tickets.TicketSet("second", "Second set", CASES[2:]),
        )

    def own_message(self, text: str, subject: str = "") -> Ticket:
        ticket = self.send(f"own: {subject}")
        return replace(ticket, subject=subject, text=text)


def test_the_tour_is_the_default_and_all_sets_can_be_taken_together(tmp_path: Path) -> None:
    offered = tickets.choices(RichDesk(tmp_path))
    assert [one.id for one in offered] == ["tour", "first", "second", "all"]
    assert len(offered[-1].cases) == 3
    with pytest.raises(DemoError, match="There are: tour, first, second, all"):
        tickets.chosen(RichDesk(tmp_path / "again"), "fourth")


def test_every_ticket_of_a_set_gets_a_scene_and_the_questions_about_all_come_with_it(
    tmp_path: Path,
) -> None:
    desk = RichDesk(tmp_path)
    scenes = tickets.scenes_of(desk, tickets.chosen(desk, "all"))
    assert [s.id for s in scenes] == ["many", "one", "two", "three", "waiting", "digest"]
    assert scenes[0].title == "1. Several tickets at once"
    decide = scenes[1].steps[-1]
    assert isinstance(decide, Decide)
    assert decide.then[0] == Mail("b")
    assert "It is solved." in scenes[1].judge[-1]
    prepared = scenes[3].steps[-1]
    assert isinstance(prepared, IfPrepared)
    assert [type(s) for s in prepared.then] == [Mail, Refused, Say, Decide]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("a.json", '[{"subject": "Hi", "body": "It is broken"}, {"text": "No title\\nmore"}]'),
        ("a.csv", 'Subject,Body\nHi,It is broken\n,"No title\nmore"\n'),
        ("a.yaml", 'tickets:\n- {title: Hi, message: It is broken}\n- {body: "No title\\nmore"}'),
        ("a.jsonl", '{"subject": "Hi", "body": "It is broken"}\n{"body": "No title\\nmore"}\n'),
    ],
)
def test_a_file_becomes_a_set(tmp_path: Path, name: str, text: str) -> None:
    (tmp_path / name).write_text(text, encoding="utf-8")
    desk = RichDesk(tmp_path / "state")
    one = tickets.chosen(desk, str(tmp_path / name))
    assert one.letters == {
        "file_1": ("Hi", "It is broken"),
        "file_2": ("No title", "No title\nmore"),
    }
    ticket = tickets.deliver(desk, one.letters, "file_1")
    assert (ticket.subject, ticket.text) == ("Hi", "It is broken")


@pytest.mark.parametrize(
    ("name", "text"), [("a.json", "{"), ("a.json", "[]"), ("a.csv", "subject\nHi\n"), ("a.txt", "")]
)
def test_a_file_that_cannot_be_used_says_why(tmp_path: Path, name: str, text: str) -> None:
    (tmp_path / name).write_text(text, encoding="utf-8")
    with pytest.raises(DemoError, match=name):
        tickets.from_file(tmp_path / name)


def test_the_person_decides_and_the_customer_answers_only_after_a_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = RichDesk(tmp_path / "state")

    def approve(_: Desk, draft: store.Draft) -> str:
        desk.settle(draft.reply_id, store.SENT)
        return ""

    monkeypatch.setattr(store, "approve_as_person", approve)
    source = tickets.chosen(desk, "first")
    person = Person("", lambda: desk.prepare("100", "Hello") and "", "", "", "", *("", "", ""))
    menu, shown = _menu(desk, person, tmp_path, tickets_from=source)
    menu.play(menu.scenes[1])
    assert desk.made == ["a", "b"]
    menu.play(menu.scenes[2])
    assert menu.done == {"one", "two"}
    assert "Claude has left it to a person" in "\n".join(shown)


def test_all_other_tickets_can_be_sent_at_once(tmp_path: Path) -> None:
    desk = RichDesk(tmp_path / "state")
    menu, shown = _menu(desk, Person(), tmp_path, tickets_from=tickets.chosen(desk, "all"))
    menu.load_all()
    menu.load_all()
    assert desk.made == ["a", "c", "d", "e"]
    assert "All tickets of this set are there." in shown


@pytest.mark.parametrize("prepared", [True, False])
def test_an_unattended_case_may_end_with_or_without_a_reply(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch, prepared: bool
) -> None:
    then = (Mail("b"), Decide("a"))
    steps = (Mail("a"), Say("Look at #{a.number}"), Decide("a", then))
    desk._scenes = [Scene("s", "S", "", steps)]
    result, records = _play(desk, Talk(desk, prepares=prepared), monkeypatch)
    assert result.problems == []
    assert desk.made == (["a", "b"] if prepared else ["a"])
    said = "No reply to #100 was prepared" in records[0]["events_outside_the_chat"]
    assert said is not prepared


def test_the_question_for_the_tickets_takes_enter_a_number_and_a_wrong_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = RichDesk(tmp_path)
    answers = ["o", "99", "2", ""]
    monkeypatch.setattr("builtins.input", lambda _: answers.pop(0))
    assert choice.ask_for_tickets(desk).id == "first"
    assert choice.ask_for_tickets(desk).id == "tour"
    assert "no set and no file '99'" in capsys.readouterr().out


@pytest.mark.parametrize("system", ["win32", "darwin", "linux"])
def test_claude_is_opened_without_keys_and_a_paid_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    started: list[Any] = []
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(computer, "_of_the_person", lambda _: "")  # the registry of Windows
    monkeypatch.setattr(computer, "find_program", lambda name, *_: f"/bin/{name}")
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: started.append((a, k)))
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_USE_BEDROCK", "HELPDESK_ACCESS_TOKEN"):
        monkeypatch.setenv(name, "FAKE_value")
    assert computer.open_claude(tmp_path)
    (command,), more = started[0]
    if system == "win32":
        assert command[1] == "/support-desk"
    else:  # a new window runs a small script
        assert " /support-desk" in Path(command[-1]).read_text("utf-8")
    assert "FAKE_value" not in more["env"].values()
    assert more["cwd"] == tmp_path
    assert command
    monkeypatch.setattr(computer, "find_program", lambda *_: None)
    assert not computer.open_claude(tmp_path)
    assert not computer.copy("text")


def test_a_refused_approval_and_a_typing_error_do_not_end_the_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = RichDesk(tmp_path / "state")
    desk.prepare("100", "Hello")
    refusals = ["wrong_passphrase", ""]

    def approve(_: Desk, draft: store.Draft) -> str:
        if refusals[0] == "":
            desk.settle(draft.reply_id, store.SENT)
        return refusals.pop(0)

    monkeypatch.setattr(store, "approve_as_person", approve)
    menu, _ = _menu(desk, Person("what", "", "approve"), tmp_path)
    assert menu._decided(store.waiting(desk.state)[0])
    assert refusals == []


@pytest.mark.parametrize("prepared", [True, False])
def test_what_happens_meanwhile_needs_a_waiting_reply(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch, prepared: bool
) -> None:
    steps = (Mail("a"), Say("Look at #{a.number}"), IfPrepared("a", (Mail("b"),)))
    desk._scenes = [Scene("s", "S", "", steps)]
    result, _ = _play(desk, Talk(desk, prepares=prepared), monkeypatch)
    assert result.problems == []
    assert desk.made == (["a", "b"] if prepared else ["a"])


def test_the_demo_ends_when_nobody_can_answer(tmp_path: Path) -> None:
    def gone(_: str) -> str:
        raise EOFError

    menu, _ = _menu(RichDesk(tmp_path / "state"), Person(), tmp_path)
    menu.ask = gone
    with pytest.raises(EOFError):
        menu._safely(menu._forward)


def test_a_scene_can_be_skipped(tmp_path: Path) -> None:
    menu, shown = _menu(RichDesk(tmp_path / "state"), Person("", "", "s", ""), tmp_path)
    menu.run()
    assert "That was everything." in "\n".join(shown)
    assert menu.done == set()


def test_a_limit_must_be_positive_and_needs_a_set(tmp_path: Path) -> None:
    for wrong in ("0", "-1", "x"):
        with pytest.raises(SystemExit):
            app.main(lambda: RichDesk(tmp_path), tmp_path, ["--limit", wrong])


def test_the_new_window_drops_paid_ways_of_the_persons_own_shell(tmp_path: Path) -> None:
    text = computer._script(tmp_path, computer.claude_command()).read_text(encoding="utf-8")
    assert "ANTHROPIC_" in text
    assert text.index("unset") < text.index("exec claude /support-desk --strict-mcp-config")


def test_the_text_is_handed_over_without_an_invisible_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    given: list[bytes] = []

    def run(_: list[str], **more: Any) -> Any:
        given.append(more["input"])
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(computer, "find_program", lambda name, *_: name)
    monkeypatch.setattr(subprocess, "run", run)
    for system in ("win32", "darwin", "linux"):
        monkeypatch.setattr(sys, "platform", system)
        assert computer.copy("/ticket-triage ä")
    assert set(given) == {"/ticket-triage ä".encode()}


def test_the_replies_on_a_network_path_are_asked_for_without_a_server_part(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Share(PureWindowsPath):
        def exists(self) -> bool:
            return True

    asked: list[str] = []

    def connect(address: str, **_: Any) -> None:
        asked.append(address)
        raise sqlite3.OperationalError("not opened")

    monkeypatch.setattr(sqlite3, "connect", connect)
    state: Any = Share(r"\\server\share")
    with pytest.raises(sqlite3.OperationalError):
        store.drafts(state)
    assert asked == [f"file:////server/share/{store.STORE}?mode=ro"]
