"""The scene with one released picture (core #261), without a helpdesk and without Claude."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.attachments.picture_file import read_picture
from saf_core.picture_release import ReleaseStore
from saf_core.picture_release import cli as picture_cli
from saf_testkit import steps, trace
from saf_testkit.guided import picture_scene, pictures, store, unattended
from saf_testkit.guided.desk import Release, Ticket
from saf_testkit.models import taken_apart
from test_guided_demo import FakeDesk, Person, _menu

SHOT = picture_scene.PICTURE.read_bytes()
TICKET = Ticket("t1", "4711", "It does not work", "Alex", "See the picture.")
STEP = Release("p", picture_scene.PICTURE_SHOWS)


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch) -> FakeReplyAdapter:
    """Like the real one: opened anew by every command."""
    attached = [
        {"attachment_id": "f1", "filename": "a.png", "mime": "image/png", "size_bytes": len(SHOT)}
    ]
    raw = {"ticket_id": "t1", "requester_ref": "contact_a", "subject": "x", "acl_scope": "l1"}
    first = {"entry_id": "m1", "kind": "client", "body": "x", "created_at": "2026-12-27T10:00:00Z"}
    made = {**raw, "number": "4711", "attachments": attached, "entries": [first]}
    made |= {"created_at": first["created_at"], "status_ref": "open", "thread_ref": "th1"}
    found = FakeReplyAdapter(tickets=[made], test_recipients=["contact_a"])
    found.attachment_files = {"f1": SHOT}
    for module in (pictures, picture_cli):
        monkeypatch.setattr(module, "load_configured_adapter", lambda _: found)
    return found


@pytest.fixture
def desk(tmp_path: Path, adapter: FakeReplyAdapter) -> FakeDesk:
    desk = FakeDesk(tmp_path / "state")
    path = desk.state / "saf.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    config["adapter"] = {"plugin": "fake"}
    config["mcp"] = {"tenant_id": "demo", "acl_scopes": ["l1"], "database": "core.db"}
    config["picture_release"] = pictures.settings(desk.state, unattended=True)
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return desk


def released(desk: FakeDesk) -> list[str]:
    return [r.approver_id for r in ReleaseStore(desk.state / pictures.STORE).of_tenant("demo")]


def test_the_made_up_picture_can_be_released() -> None:
    picture = read_picture(SHOT)
    assert (picture.kind, picture.width, picture.height) == ("png", 760, 300)


def test_the_script_releases_the_picture_of_the_ticket(desk: FakeDesk) -> None:
    result = unattended.Result(picture_scene.picture("p"))
    run = unattended.Acceptance.__new__(unattended.Acceptance)
    run.desk, run.tickets = desk, {"p": TICKET}
    run._release(STEP, result)
    assert not result.problems and released(desk) == ["scripted-test-approver"]
    assert "EX-4417" in result.events[0]


def test_a_refused_release_fails_the_scene(desk: FakeDesk, adapter: FakeReplyAdapter) -> None:
    adapter.test_system = False
    result = unattended.Result(picture_scene.picture("p"))
    run = unattended.Acceptance.__new__(unattended.Acceptance)
    run.desk, run.tickets = desk, {"p": TICKET}
    run._release(STEP, result)
    assert "not_a_test_target" in result.problems[0] and not released(desk)


def test_the_person_releases_in_the_window_and_can_try_again(
    desk: FakeDesk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = ["not_released", ""]
    asked: list[str] = []

    def person(_: Any, ticket: Ticket) -> str:
        asked.append(ticket.id)
        return answers.pop(0)

    monkeypatch.setattr(pictures, "release_as_person", person)
    window, shown = _menu(desk, Person(""), tmp_path)
    window.tickets["p"] = TICKET
    assert window._step(STEP)
    assert asked == ["t1", "t1"] and "Not released: not released." in shown


def test_the_persons_command_names_ticket_and_file(
    desk: FakeDesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    commands: list[list[str]] = []
    monkeypatch.setattr(pictures, "registered", lambda _: "")

    def asked(command: list[str], _: Any) -> str:
        commands.append(command)
        return ""

    monkeypatch.setattr(pictures, "asked", asked)
    assert pictures.release_as_person(desk, TICKET) == ""
    [command] = commands
    assert command[:2] == ["picture", "release"]
    assert command[-6:] == ["--ticket", "t1", "--file", "f1", "--approver", store.APPROVER]


def test_an_answer_with_a_picture_is_its_own_step() -> None:
    builder = trace.TraceBuilder("demo")
    call = {"type": "tool_use", "id": "1", "name": steps.FILE, "input": {"file_id": "f1"}}
    builder.feed({"type": "assistant", "id": "r", "content": [call]})
    about = {"type": "text", "text": json.dumps({"picture": {"file_id": "f1", "kind": "png"}})}
    marks = [{"type": "text", "text": t} for t in ("<untrusted_picture>", "</untrusted_picture>")]
    image = {"type": "image", "source": {"type": "base64", "data": "QUJD"}}
    content = [about, marks[0], image, marks[1]]
    answer = {"type": "tool_result", "tool_use_id": "1", "content": content, "is_error": False}
    builder.feed({"type": "user", "content": [answer]})
    [step] = taken_apart(builder.trace.tool_calls)
    assert step.name == steps.FILE_PICTURE and step.result == {"file_id": "f1", "kind": "png"}
    assert "QUJD" not in builder.trace.tool_calls[0].text
