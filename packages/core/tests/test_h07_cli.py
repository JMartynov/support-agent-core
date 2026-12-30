"""``saf-cli reply``, the approver's command."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import pytest
import yaml
from h07_testkit import KEYWORDS, SWITCH_ON, TENANT, TEXT, reply_ticket, run
from saf_adapter_sdk import ReplyContext
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.config import load_config
from saf_core.models import DraftReplyProposal
from saf_core.reliability.cli import main as saf_cli
from saf_core.replies import approvers, cli
from saf_core.replies.config import load_replies_config
from saf_core.replies.desk import ReplyDesk
from saf_core.replies.screen import framed, printable

PASSPHRASE = "FAKE correct horse battery"  # noqa: S105 - test value


class Terminal:
    """A person at a terminal (or not): scripted answers and everything that was printed."""

    def __init__(self, *answers: str, interactive: bool = True) -> None:
        self.answers = list(answers)
        self.lines: list[str] = []
        self.console = cli.Console(
            interactive=lambda: interactive,
            passphrase=lambda _prompt: self.answers.pop(0),
            write=self.lines.append,
            ask=lambda _prompt: "",
            columns=lambda: 80,
        )

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


class Install:
    def __init__(self, root: Path, adapter: FakeReplyAdapter, **replies: Any) -> None:
        self.adapter = adapter
        self.path = root / "saf.yaml"
        (root / "policy.yaml").write_text(
            yaml.safe_dump(
                {"topics": {"connectivity_dns": {"risk": "LOW"}}, "topic_keywords": KEYWORDS}
            )
        )
        (root / "kill_switch.yaml").write_text(SWITCH_ON)
        config = {
            "adapter": {"plugin": "fake"},
            "core": {"policy_files": ["policy.yaml"], "kill_switch_file": "kill_switch.yaml"},
            "mcp": {"tenant_id": TENANT, "acl_scopes": ["l1"]},
            "customer_replies": {"enabled": True, **replies},
        }
        self.path.write_text(yaml.safe_dump(config))

    def prepare(self, text: str = TEXT) -> str:
        config = load_config(self.path)
        section = load_replies_config(config)
        sender = cli.build_sender(config, section)
        desk = ReplyDesk(sender.gate, sender.records, section)
        draft = run(desk.prepare("t1", DraftReplyProposal(text=text))).draft
        assert draft is not None
        return draft.reply_id

    def reply(self, terminal: Terminal, command: str, *args: str) -> int:
        argv = ["reply", command, "--config", str(self.path), *args]
        return cli.main(argv, terminal.console)

    def register(self) -> None:
        terminal = Terminal(PASSPHRASE, PASSPHRASE)
        assert self.reply(terminal, "register", "--approver", "staff_alice") == 0


@pytest.fixture
def adapter(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeReplyAdapter]:
    fake = FakeReplyAdapter(tickets=[reply_ticket()], test_recipients=["contact_a"])
    monkeypatch.setattr(cli, "load_configured_adapter", lambda _config: fake)
    yield fake


@pytest.fixture
def install(tmp_path: Path, adapter: FakeReplyAdapter) -> Install:
    return Install(tmp_path, adapter)


def _approve(install: Install, terminal: Terminal, reply_id: str) -> int:
    who = ("--approver", "staff_alice")
    return install.reply(terminal, "approve", "--reply-id", reply_id, *who)


def test_h07_tc_40_person_reads_approves_and_sends(install: Install) -> None:
    install.register()
    terminal = Terminal(PASSPHRASE)
    assert _approve(install, terminal, install.prepare()) == 0
    assert all(line in terminal.text for line in framed(TEXT, "REPLY"))
    assert '"state": "SENT"' in terminal.text
    assert install.adapter.replies("t1") == [TEXT]


@pytest.mark.parametrize("number", ["482913", None, " t1 ", "  "])
def test_h18_the_approver_sees_number_subject_and_recipient(
    install: Install, number: str | None
) -> None:
    """The number is what people see in the helpdesk; the id may be another one."""
    install.adapter._ticket("t1").raw["number"] = number
    install.register()
    terminal = Terminal("")
    assert _approve(install, terminal, install.prepare()) == 1
    other = number == "482913"
    shown = [("Ticket", "482913" if other else "t1"), ("Topic", "Cannot connect")]
    shown += [("To", "contact_a@example.test"), *([("Ticket id", "t1")] if other else [])]
    lines = terminal.text.split("\n")
    assert all(framed(value, name)[0] in lines for name, value in shown)
    assert ("Ticket id" in terminal.text) == other


def test_issue117_the_helpdesk_answers_with_another_ticket(
    install: Install, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """For example after a merge. The approver must not see one ticket and write to another."""
    install.register()
    reply_id, read = install.prepare(), install.adapter.get_reply_context

    async def another(*args: Any, **kwargs: Any) -> ReplyContext:
        return (await read(*args, **kwargs)).model_copy(update={"ticket_id": "t2"})

    monkeypatch.setattr(install.adapter, "get_reply_context", another)
    terminal = Terminal(PASSPHRASE)
    assert _approve(install, terminal, reply_id) == 1
    assert "ticket_changed" in capsys.readouterr().err
    assert terminal.answers == [PASSPHRASE] and install.adapter.replies("t1") == []


@pytest.mark.parametrize(
    ("answer", "reason"),
    [("FAKE wrong passphrase", "approver_not_authenticated"), ("", "not_approved")],
)
def test_h07_tc_41_wrong_or_empty_passphrase(
    install: Install, capsys: pytest.CaptureFixture[str], answer: str, reason: str
) -> None:
    install.register()
    assert _approve(install, Terminal(answer), install.prepare()) == 1
    assert reason in capsys.readouterr().err
    assert install.adapter.replies("t1") == []


def test_h07_tc_41_no_terminal_no_approval(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    install.register()
    reply_id = install.prepare()
    piped = Terminal(PASSPHRASE, PASSPHRASE, interactive=False)
    assert _approve(install, piped, reply_id) == 1
    assert install.reply(piped, "register", "--approver", "staff_new") == 1
    assert capsys.readouterr().err.count("needs_an_interactive_terminal") == 2
    assert piped.answers == [PASSPHRASE, PASSPHRASE]


def test_h07_tc_41_real_entry_point_refuses_without_a_terminal(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["--config", str(install.path), "--reply-id", install.prepare(), "--approver", "a"]
    assert saf_cli(["reply", "approve", *argv]) == 1  # pytest has no interactive terminal
    assert "needs_an_interactive_terminal" in capsys.readouterr().err


def test_h07_tc_42_approver_file_holds_no_passphrase_and_cannot_be_overwritten(
    install: Install, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    install.register()
    content = (tmp_path / "saf_approvers.json").read_text(encoding="utf-8")
    assert PASSPHRASE not in content and set(json.loads(content)) == {"$version", "staff_alice"}
    who = "jane.doe@example.test"
    for name, new in (("staff_alice", PASSPHRASE), ("b", "short"), (who, PASSPHRASE)):
        args = ("register", "--approver", name, "--by", "staff_alice")
        assert install.reply(Terminal(PASSPHRASE, new, new), *args) == 1
    err = capsys.readouterr().err
    for reason in ("already_registered", "passphrase_too_short", "invalid_approver_id"):
        assert reason in err


def test_h07_tc_43_message_while_the_person_reads(install: Install) -> None:
    install.register()
    reply_id = install.prepare()
    terminal = Terminal()

    def type_slowly(_prompt: str) -> str:
        install.adapter.add_customer_message("t1", "Wait, please.")
        return PASSPHRASE

    console = replace(terminal.console, passphrase=type_slowly)
    argv = ["reply", "approve", "--config", str(install.path), "--reply-id", reply_id]
    assert cli.main([*argv, "--approver", "staff_alice"], console) == 1
    assert "Approver staff_alice" in terminal.text  # the passphrase was accepted
    assert install.adapter.replies("t1") == []


def test_h07_tc_44_scripted_approval_only_when_configured_and_allowlisted(
    tmp_path: Path, adapter: FakeReplyAdapter, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter.test_recipients.clear()
    off = Install(tmp_path, adapter)
    args = ("test-approve", "--reply-id", off.prepare())
    assert off.reply(Terminal(interactive=False), *args) == 1
    on = Install(tmp_path, adapter, scripted_approver={"enabled": True})
    assert on.reply(Terminal(interactive=False), *args) == 1
    err = capsys.readouterr().err
    assert "scripted_approver_off" in err and "not_a_test_target" in err
    adapter.test_recipients.add("contact_a")
    assert on.reply(Terminal(interactive=False), *args) == 0
    assert adapter.replies("t1") == [TEXT]


def test_h07_tc_45_list_check_cancel_and_resolve(install: Install) -> None:
    install.register()
    reply_id = install.prepare()
    listing = Terminal()
    assert install.reply(listing, "list") == 0
    assert reply_id in listing.text and "please check" not in listing.text
    person = ("--approver", "staff_alice", "--outcome", "delivered")
    assert install.reply(Terminal(PASSPHRASE), "resolve", "--reply-id", reply_id, *person) == 1
    assert install.reply(Terminal(), "cancel", "--reply-id", reply_id) == 0
    assert install.reply(Terminal(), "check", "--reply-id", reply_id) == 0
    assert install.adapter.replies("t1") == []


def test_h07_tc_45_not_configured_and_usage_errors(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    assert install.reply(Terminal(), "send") == 2
    config = yaml.safe_load(install.path.read_text())
    del config["customer_replies"]
    install.path.write_text(yaml.safe_dump(config))
    assert install.reply(Terminal(), "list") == 1
    assert "customer_replies_not_configured" in capsys.readouterr().err


def test_h07_tc_45_control_characters_are_visible() -> None:
    shown = printable("a\x1b[2Jb\u202ec\nd")
    assert "\x1b" not in shown and "\u202e" not in shown and shown.endswith("c\nd")


# ------------------------------------------------------------------ review round 1


def _database(install: Install) -> Path:
    return cli.identity(load_config(install.path))[1]


def test_h2_long_replies_are_paged_and_can_be_stopped(install: Install) -> None:
    install.register()
    text = "\n".join(f"Step {i}: open the next menu." for i in range(60))
    asked: list[str] = []
    terminal = Terminal(PASSPHRASE)

    def stop(prompt: str) -> str:
        asked.append(prompt)
        return "q"

    console = replace(terminal.console, ask=stop)
    args = ["reply", "approve", "--approver", "staff_alice", "--config", str(install.path)]
    assert cli.main([*args, "--reply-id", install.prepare(text)], console) == 1
    assert len(asked) == 1 and install.adapter.replies("t1") == []


def test_m5_approval_shows_who_is_registered_since_when(install: Install) -> None:
    install.register()
    terminal = Terminal(PASSPHRASE)
    _approve(install, terminal, install.prepare())
    assert "Approver staff_alice, key " in terminal.text and ", registered 20" in terminal.text


def test_m5_registering_is_audited_and_the_second_needs_the_first(install: Install) -> None:
    install.register()
    alone = Terminal(PASSPHRASE, PASSPHRASE)
    assert install.reply(alone, "register", "--approver", "staff_bob") == 1
    other = "FAKE another passphrase"
    vouched = Terminal(PASSPHRASE, other, other)
    args = ("register", "--approver", "staff_bob", "--by", "staff_alice")
    assert install.reply(vouched, *args) == 0
    with sqlite3.connect(_database(install)) as conn:
        rows = conn.execute("SELECT decision_json FROM audit_trail_decisions ORDER BY seq")
        records = [str(row[0]) for row in rows]
    found = [r for r in records if "approver_registration" in r]
    assert len(found) == 2 and "staff_bob" in found[1] and "staff_alice" in found[1]


def test_acceptance_stages_reject_and_edit(install: Install, tmp_path: Path) -> None:
    terminal = Terminal()
    first = install.prepare()
    new = tmp_path / "new.txt"
    new.write_bytes(b"Hello,\r\n\r\nplease check the DNS settings.\r\n")
    assert install.reply(terminal, "edit", "--reply-id", first, "--text-file", str(new)) == 0
    edited = json.loads(terminal.lines[-1])
    assert edited["state"] == "PREPARED" and edited["reply_id"] != first
    assert edited["stages"] == {
        "prepared": True,
        "approved": False,
        "approved_by": None,
        "sent": False,
        "delivery": None,
        "finished": False,
    }
    args = ("reject", "--reply-id", edited["reply_id"], "--reason")
    assert install.reply(terminal, *args, "Contains a name") == 2
    assert install.reply(terminal, *args, "wrong_answer") == 0
    assert install.reply(terminal, "status", "--reply-id", edited["reply_id"]) == 0
    done = json.loads(terminal.lines[-1])
    assert (done["state"], done["reason"]) == ("CANCELLED", "rejected:wrong_answer")
    assert done["stages"]["finished"] and install.adapter.replies("t1") == []


def test_an_edit_with_a_character_that_would_be_lost_is_refused(
    install: Install,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    usual = install.adapter.get_capabilities

    async def loses() -> Any:
        ranges = ((0xA9, 0xAE),)
        return (await usual()).model_copy(update={"unstorable_characters": ranges})

    monkeypatch.setattr(install.adapter, "get_capabilities", loses)
    first = install.prepare()
    new = tmp_path / "new.txt"
    new.write_text("Hello,\n\nplease open \u00abNet\u00adwork\u00bb.", encoding="utf-8")
    args = ("--reply-id", first, "--text-file", str(new))
    assert install.reply(Terminal(), "edit", *args) == 1
    refused = json.loads(capsys.readouterr().err)["refused"]
    assert refused[0] == "helpdesk_cannot_keep_characters"
    assert [reason for reason in refused if reason.startswith("character:")] == [
        "character:U+00AB (LEFT-POINTING DOUBLE ANGLE QUOTATION MARK)",
        "character:U+00AD (SOFT HYPHEN)",
    ]
    terminal = Terminal()
    assert install.reply(terminal, "status", "--reply-id", first) == 0
    assert json.loads(terminal.lines[-1])["state"] == "PREPARED", "the first draft is untouched"


@pytest.mark.parametrize("content", [b"\xff\xfe", b"x" * 70_000, None])
def test_edit_with_an_unusable_file(install: Install, tmp_path: Path, content: Any) -> None:
    new = tmp_path / "new.txt"
    if content is not None:
        new.write_bytes(content)
    args = ("edit", "--reply-id", install.prepare(), "--text-file", str(new))
    assert install.reply(Terminal(), *args) == 2


# --------------------------------------------------- last look and renewed key
def test_a_renewed_key_is_in_the_audit_trail(install: Install) -> None:
    salt = bytes(range(16))
    key, check = approvers._derive(PASSPHRASE, salt, "n=32768,r=8,p=1")
    old: dict[str, Any] = {
        "salt": salt.hex(),
        "check": check,
        "registered_at": "2026-01-01T00:00:00+00:00",
        "registered_by": "first_approver",
        "rights": {"may": ["approve_replies", "register_others"], "by": "staff_alice", "at": ""},
    }
    old = approvers._sealed("staff_alice", old, partial(approvers._mac, key))
    file = load_replies_config(load_config(install.path)).approver_file
    file.write_text(json.dumps({"$version": 2, "staff_alice": old}), encoding="utf-8")
    terminal = Terminal(PASSPHRASE, PASSPHRASE)
    assert _approve(install, terminal, install.prepare()) == 0
    new = json.loads(file.read_text("utf-8"))["staff_alice"]
    keys = [f"key_before:{approvers._fingerprint(old)}", f"key_after:{approvers._fingerprint(new)}"]
    assert _approve(install, terminal, install.prepare(TEXT + " Second.")) == 0
    with closing(sqlite3.connect(_database(install))) as conn:
        rows = conn.execute("SELECT decision_json FROM audit_trail_decisions").fetchall()
    (found,) = [json.loads(r[0]) for r in rows if "approver_key_renewal" in r[0]]
    assert found["reasons"] == ["approver:staff_alice", *keys]


def test_settings_that_change_before_the_passphrase_stop_the_reply(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    install.register()
    terminal = Terminal()

    def passphrase(_: str) -> str:
        config = yaml.safe_load(install.path.read_text("utf-8"))
        config["customer_replies"]["enabled"] = False
        install.path.write_text(yaml.safe_dump(config), encoding="utf-8")
        return PASSPHRASE

    terminal.console = replace(terminal.console, passphrase=passphrase)
    assert _approve(install, terminal, install.prepare()) == 1
    assert "settings_changed" in capsys.readouterr().err
    assert install.adapter.replies("t1") == []
