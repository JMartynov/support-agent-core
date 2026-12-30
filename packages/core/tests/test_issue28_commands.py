"""The approver's commands: who may, giving and taking rights, and what is recorded."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import TENANT, reply_ticket
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.config import load_config
from saf_core.replies import cli
from saf_core.replies.config import load_replies_config
from saf_storage_sqlite import init_db
from test_h07_cli import PASSPHRASE, Install, Terminal
from test_issue28_approver_limits import OTHER, quick, version_1
from test_issue73_doubts import PROMISE
from test_issue102_ticket_changes import ASSIGN, Person
from test_issue102_ticket_changes import Bench as ChangeBench
from test_issue102_ticket_changes import command as change
from test_issue102_ticket_changes import install as change_install
from test_issue261_picture_release import Bench as PictureBench

__all__ = ["quick"]
BOB = ("--approver", "staff_bob")
BY = ("--by", "staff_alice")


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Install]:
    fake = FakeReplyAdapter(tickets=[reply_ticket()], test_recipients=["contact_a"])
    monkeypatch.setattr(cli, "load_configured_adapter", lambda _config: fake)
    made = Install(tmp_path, fake)
    made.register()
    yield made


def add_bob(install: Install, *may: str) -> None:
    rights = [part for right in may for part in ("--may", right)]
    terminal = Terminal(PASSPHRASE, OTHER, OTHER)
    assert install.reply(terminal, "register", *BOB, *BY, *rights) == 0
    assert json.loads(terminal.lines[-1])["may"] == sorted(may)


def refusal(capsys: pytest.CaptureFixture[str]) -> list[str]:
    return list(json.loads(capsys.readouterr().err)["refused"])


def records(install: Install) -> list[dict[str, Any]]:
    database = cli.identity(load_config(install.path))[1]
    conn = init_db(database).connect()
    try:
        rows = conn.execute(
            "SELECT decision_json, created_at FROM audit_trail_decisions WHERE tenant_id = ? "
            "ORDER BY seq",
            (TENANT,),
        ).fetchall()
    finally:
        conn.close()
    return [{**json.loads(row[0]), "when": row[1]} for row in rows]


def test_the_window_says_who_may(install: Install, capsys: pytest.CaptureFixture[str]) -> None:
    add_bob(install, "approve_replies")
    terminal = Terminal()  # nobody is asked for a passphrase
    reply_id = install.prepare(PROMISE)
    assert install.reply(terminal, "approve", "--reply-id", reply_id, *BOB) == 1
    assert refusal(capsys) == ["approver_may_not:confirm:unsupported_promise"]
    assert "staff_bob may not approve this" in terminal.text
    assert "These approvers may: staff_alice." in terminal.text
    assert install.adapter.replies("t1") == []


def test_with_the_right_the_reply_is_sent(install: Install) -> None:
    add_bob(install, "approve_replies")
    reply_id = install.prepare()
    assert install.reply(Terminal(OTHER), "approve", "--reply-id", reply_id, *BOB) == 0
    assert len(install.adapter.replies("t1")) == 1


def test_an_unknown_approver_gets_the_usual_answer(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    who = ("--reply-id", install.prepare(), "--approver", "staff_zoe")
    assert install.reply(Terminal(OTHER), "approve", *who) == 1
    assert refusal(capsys) == ["approver_not_authenticated"]


def test_changes_of_rights_are_recorded_with_who_and_when(install: Install) -> None:
    add_bob(install, "approve_replies")
    both = Terminal(PASSPHRASE, OTHER)
    assert install.reply(both, "rights", *BOB, *BY, "--may", "change:every") == 0
    assert install.reply(Terminal(PASSPHRASE), "unregister", *BOB, *BY) == 0
    listing = Terminal()
    assert install.reply(listing, "approvers") == 0
    [alice] = json.loads(listing.text)
    assert alice["approver"] == "staff_alice" and "register_others" in alice["may"]
    found = records(install)[1:]
    keys = {r["reasons"].pop(1) for r in found}  # the same entry of staff_bob each time
    assert len(keys) == 1 and keys.pop().startswith("key:")
    assert [(r["action"], r["approved_by"], r["reasons"]) for r in found] == [
        (
            "approver_registration",
            "staff_alice",
            ["approver:staff_bob", "may:approve_replies"],
        ),
        (
            "approver_rights_change",
            "staff_alice",
            ["approver:staff_bob", "may:change:every", "before:approve_replies"],
        ),
        (
            "approver_removal",
            "staff_alice",
            ["approver:staff_bob", "may:nothing", "before:change:every"],
        ),
    ]
    assert all(r["when"] for r in found)


@pytest.mark.parametrize("name", ["register", "rights", "confirm-rights", "unregister"])
def test_a_program_without_a_window_changes_nothing(
    install: Install, name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    piped = Terminal(PASSPHRASE, OTHER, OTHER, interactive=False)
    assert install.reply(piped, name, *BOB) == 1
    assert refusal(capsys) == ["needs_an_interactive_terminal"]


def test_an_unknown_right_is_named(install: Install, capsys: pytest.CaptureFixture[str]) -> None:
    assert install.reply(Terminal(), "register", *BOB, *BY, "--may", "every") == 2
    assert (
        "unknown right 'every'; known: all, approve_articles, approve_replies"
        in capsys.readouterr().err
    )


def test_an_old_entry_is_confirmed_by_a_command(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    path = load_replies_config(load_config(install.path)).approver_file
    version_1(path, "staff_dora", "staff_emil")  # nothing about them is recorded
    who = ("--reply-id", install.prepare(), "--approver", "staff_dora")
    terminal = Terminal()
    assert install.reply(terminal, "approve", *who) == 1
    assert refusal(capsys) == ["approver_rights_not_confirmed"]
    assert "confirm-rights --approver staff_dora" in terminal.text
    alice = ("--approver", "staff_dora", "--may", "all")
    assert install.reply(Terminal(PASSPHRASE), "confirm-rights", *alice) == 0
    assert install.reply(Terminal(PASSPHRASE), "approve", *who) == 0
    [record] = [r for r in records(install) if r["action"] == "approver_rights_confirmed"]
    assert record["approved_by"] == "staff_dora" and "may:confirm:every" in record["reasons"]


def test_a_ticket_change_needs_the_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    b = ChangeBench(tmp_path)
    config = change_install(b, monkeypatch)
    first = Person(PASSPHRASE, PASSPHRASE)
    assert change(monkeypatch, first, "register", "--approver", "staff_alice", *config) == 0
    new = (*BOB, *BY, "--may", "change:status_ref", *config)
    assert change(monkeypatch, Person(PASSPHRASE, OTHER, OTHER), "register", *new) == 0
    capsys.readouterr()
    what = ("--change-id", b.propose(ASSIGN), *BOB, *config)
    assert change(monkeypatch, Person(), "approve", *what) == 1
    assert refusal(capsys) == ["approver_may_not:change:assigned_staff_ref"]
    assert b.adapter.post_calls == 0


def test_a_picture_needs_the_right(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    b = PictureBench(tmp_path, monkeypatch)
    assert b.run("register", "--approver", "staff_alice") == 0
    assert b.run("register", "--approver", "staff_1", *BY, "--may", "approve_replies") == 0
    assert b.release() == 1 and refusal(capsys) == ["approver_may_not:release_pictures"]
    assert b.opened == [] and b.live() is None  # not even loaded
    assert b.run("rights", "--approver", "staff_1", *BY, "--may", "release_pictures") == 0
    assert b.release() == 0 and b.live().approver_id == "staff_1"
