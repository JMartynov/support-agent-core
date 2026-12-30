"""``saf-cli health`` names the ticket behind each finding, and the command that settles it."""

from __future__ import annotations

import json
import shlex
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from core_testkit import TENANT
from h07_testkit import reply_ticket
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.changes import cli as change_cli
from saf_core.changes.models import ChangeState
from saf_core.changes.store import ChangeStore
from saf_core.fsm.persistence import RunStore
from saf_core.reliability import cli, needs_person, note_cli, run_notes
from saf_core.reliability.ledger import LastWriteNotRecordedError
from saf_core.reliability.restore import RestoreState
from saf_core.replies import cli as reply_cli
from saf_core.replies.models import ReplyState
from saf_core.replies.sender import ReplySender
from saf_storage_sqlite import init_db
from test_h07_cli import Install, _database
from test_issue126_health import FOUND, Site, _ago, site
from test_issue241_run_notes import lost, settle

__all__ = ["site"]
PARSERS = {"reply": reply_cli._parser, "note": note_cli._parser, "change": change_cli._parser}


def report(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, Any]]:
    capsys.readouterr()
    code = cli.main(["health", *args])
    out = capsys.readouterr()
    found: dict[str, Any] = json.loads(out.out or out.err)
    return code, found


def listed(site: Site) -> list[dict[str, Any]]:
    return list(site.health()[1]["needs_a_person"])


def accepted(command: str) -> bool:
    """The command as a person copies it, with one word in capital letters filled in."""
    program, *args = shlex.split(command.replace("OUTCOME", "delivered"))
    parser = PARSERS.get(args[0])
    parsed = parser().parse_args(args[1:]) if parser else cli._parser().parse_args(args)
    return program == "saf-cli" and parsed is not None


def chat_note(
    site: Site,
    status: str,
    tool: str = "save_engineer_note",
    ended: bool = True,
    ending: str = "",
) -> None:
    now = datetime.now(UTC).isoformat()
    site.run(
        ticket_id="t7",
        trigger_event_id=f"mcp:{tool}:saf-1234",
        started_at=_ago(hours=2),
        finished_at=now if ended else None,
    )
    row = {"tenant_id": TENANT, "idempotency_key": "chat", "step_index": 0, "payload_hash": "h"}
    times = {"created_at": _ago(hours=2), "updated_at": _ago(hours=2)}
    row |= {"correlation_id": f"saf-1234{ending}", "status": status, **times}
    site.insert("execution_ledger", row)


def test_nothing_found_is_an_empty_list(site: Site) -> None:
    site.searches(FOUND)
    code, found = site.health()
    assert (code, found["needs_a_person"], found["needs_a_person_not_shown"]) == (0, [], 0)


def test_an_event_that_was_set_aside_is_gone_after_its_command(
    site: Site, capsys: pytest.CaptureFixture[str]
) -> None:
    event = {"ticket_id": "t2", "trigger_event_id": "ev1", "error_code": "TICKET_PARSE_ERROR"}
    site.run(fsm_state="DEAD_LETTER", started_at=_ago(hours=5), **event)
    (one,) = listed(site)
    assert (one["ticket_id"], one["reason"], one["age_min"]) == ("t2", "set_aside", 300)
    assert accepted(one["settle_with"].replace("\\", "/"))
    assert (
        cli.main(["dlq", "replay", "--tenant", TENANT, "--db", str(site.db.path)] + _run(one)) == 0
    )
    capsys.readouterr()
    assert listed(site) == []


def _run(one: dict[str, Any]) -> list[str]:
    return ["--run-id", str(one["id"])]


def test_the_note_of_a_run_is_gone_after_it_was_settled(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_notes, "_now", lambda: datetime.now(UTC) + timedelta(hours=1))
    h = lost(tmp_path)
    where = ("--tenant", TENANT, "--db", str(h.db.path))
    (one,) = report(capsys, *where)[1]["needs_a_person"]
    assert (one["ticket_id"], one["reason"]) == ("t_clean", "unclear_note")
    assert accepted(one["settle_with"].replace("\\", "/")) and one["id"] in one["settle_with"]
    assert settle(h, "--missing", one["id"]) == 0
    assert report(capsys, *where)[1]["needs_a_person"] == []


def test_a_note_of_a_crashed_run_names_the_tickets_of_that_time(site: Site) -> None:
    """The run itself is not listed as well, also when it is old enough."""
    site.run(ticket_id="t3", trigger_event_id="ev1", started_at=_ago(hours=2), finished_at=None)
    key = "b" * 64
    row = {"tenant_id": TENANT, "idempotency_key": key, "step_index": 0, "payload_hash": "h"}
    times = {"created_at": _ago(hours=2), "updated_at": _ago(hours=2)}
    row |= {"correlation_id": f"saf-{key[:24]}", "status": "PENDING", **times}
    site.insert("execution_ledger", row)
    (one,) = listed(site)
    assert (one["ticket_id"], one["possible_tickets"]) == (None, ["t3"])
    assert "--ticket TICKET_ID" in one["settle_with"]
    assert one["remark"]
    conn = site.db.connect()
    conn.execute("UPDATE execution_ledger SET status = 'SUCCEEDED'")
    conn.close()
    assert listed(site)[0]["reason"] == "run_without_an_end"  # until a person has recorded it
    site.run(ticket_id="t3", trigger_event_id="ev2", started_at=_ago(minutes=90), finished_at=None)
    said = {"ticket_id": "t3", "action": "note_found_recorded", "idempotency_key": key}
    site.audit.append(TENANT, "note_settled", said)
    (other,) = listed(site)  # another event of this ticket, which nobody answered
    assert (other["ticket_id"], other["age_min"]) == ("t3", 90)


def test_the_warning_for_an_engineers_note_is_listed_once(site: Site) -> None:
    chat_note(site, "AMBIGUOUS", ended=False, ending=".warn")
    conn = site.db.connect()
    conn.execute("UPDATE workflow_runs SET trigger_event_id = trigger_event_id || '.eng.12ab'")
    conn.close()
    (one,) = listed(site)
    assert (one["id"], one["ticket_id"]) == ("saf-1234.warn", "t7")
    assert one["settle_with"].startswith("no command")


def test_a_chat_note_that_stopped_in_the_middle_is_listed_once(site: Site) -> None:
    chat_note(site, "AMBIGUOUS", ended=False)
    (one,) = listed(site)
    assert (one["ticket_id"], one["reason"], one["age_min"]) == ("t7", "unclear_note", 120)
    assert "note absent" in one["settle_with"] and "--ticket t7" in one["settle_with"]
    assert accepted(one["settle_with"].replace("\\", "/"))


@pytest.mark.parametrize(
    ("status", "tool"), [("RECONCILING", "save_engineer_note"), ("AMBIGUOUS", "hand_over")]
)
def test_a_note_without_a_command_says_so(site: Site, status: str, tool: str) -> None:
    chat_note(site, status, tool)
    (one,) = listed(site)
    assert one["ticket_id"] == "t7" and one["settle_with"].startswith("no command")


def test_a_stopped_run_is_listed_until_a_later_run_ends(site: Site) -> None:
    event = {"ticket_id": "t4", "trigger_event_id": "ev9"}
    site.run(started_at=_ago(minutes=30), finished_at=None, **event)
    assert listed(site) == []  # it may still work
    site.run(started_at=_ago(hours=3), finished_at=None, **event)
    (one,) = listed(site)
    assert (one["ticket_id"], one["reason"]) == ("t4", "run_without_an_end")
    site.run(ticket_id="t4", trigger_event_id="ev10")
    assert len(listed(site)) == 1  # another event answers nothing
    failed = site.run(**event, error_code="AdapterTimeoutError")
    site.audit.append(TENANT, "RUN", {"outcome": "FAILED"}, failed)
    site.audit.append(TENANT, "RUN", {"outcome": "STALE_CONTEXT_ABORT"}, site.run(**event))
    assert len(listed(site)) == 1  # these did not do the work
    without_ai = site.run(**event, error_code="AI_UNAVAILABLE")
    site.audit.append(TENANT, "RUN", {"outcome": "SUCCEEDED"}, without_ai)
    assert listed(site) == [] and site.health()[0] == 0


def test_a_stopped_run_that_was_set_aside_later_is_listed_once(site: Site) -> None:
    event = {"ticket_id": "t4", "trigger_event_id": "ev9"}
    site.run(started_at=_ago(hours=3), finished_at=None, **event)
    site.run(fsm_state="DEAD_LETTER", error_code="TICKET_PARSE_ERROR", **event)
    (one,) = listed(site)
    assert one["reason"] == "set_aside"


@pytest.mark.parametrize("draft", ["reply_1", "change_1"])
def test_what_was_stopped_before_it_began_needs_nobody(site: Site, draft: str) -> None:
    """``check`` closes its step like this; no command could change it any more."""
    now = _ago(hours=2)
    row = {"tenant_id": TENANT, "idempotency_key": "k", "step_index": 0, "payload_hash": "h"}
    row |= {"correlation_id": draft, "created_at": now, "updated_at": now}
    site.insert("execution_ledger", {**row, "status": "PARTIAL_FAILURE"})
    assert site.health()[0] == 0 and listed(site) == []
    note = {**row, "idempotency_key": "n", "correlation_id": "saf-1", "status": "PARTIAL_FAILURE"}
    site.insert("execution_ledger", note)
    assert [one["id"] for one in listed(site)] == ["saf-1"]


def test_a_strange_event_is_no_crash(site: Site) -> None:
    site.run(ticket_id="t1", trigger_event_id="mcp:x", started_at=_ago(hours=2), finished_at=None)
    assert [one["ticket_id"] for one in listed(site)] == ["t1"]


def test_an_error_of_the_program_is_not_exit_code_1(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.searches(FOUND)
    monkeypatch.setattr(needs_person, "in_main_database", lambda *_: 1 // 0)
    code, found = site.health()
    assert (code, found["ok"]) == (2, False)


def test_of_many_only_the_oldest_are_shown(site: Site) -> None:
    for minutes in range(needs_person.MOST_SHOWN + 3):
        site.run(fsm_state="DEAD_LETTER", ticket_id="t", started_at=_ago(minutes=minutes))
    found = site.health()[1]
    ages = [one["age_min"] for one in found["needs_a_person"]]
    assert len(ages) == needs_person.MOST_SHOWN and ages == sorted(ages, reverse=True)
    assert found["needs_a_person_not_shown"] == 3 and ages[0] == needs_person.MOST_SHOWN + 2


def test_a_strange_id_does_not_get_into_a_command(site: Site) -> None:
    site.run(fsm_state="DEAD_LETTER", ticket_id="t 1; shutdown")
    conn = site.db.connect()
    conn.execute("UPDATE workflow_runs SET run_id = 'run_1; shutdown'")
    conn.close()
    (one,) = listed(site)
    assert "shutdown" not in one["settle_with"] and "--run-id RUN_ID" in one["settle_with"]


def test_another_tenant_is_not_listed(site: Site) -> None:
    site.searches(FOUND)
    site.run("tenant_other", fsm_state="DEAD_LETTER", ticket_id="t1")
    site.run("tenant_other", ticket_id="t1", started_at=_ago(hours=2), finished_at=None)
    times = {"created_at": _ago(hours=2), "updated_at": _ago(hours=2)}
    row = {"tenant_id": "tenant_other", "idempotency_key": "k", "step_index": 0}
    row |= {"payload_hash": "h", "correlation_id": "reply_1", "status": "AMBIGUOUS", **times}
    site.insert("execution_ledger", row)
    assert listed(site) == []


# ------------------------------------------------------------------ replies and ticket changes


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Install:
    fake = FakeReplyAdapter(tickets=[reply_ticket()], test_recipients=["contact_a"])
    monkeypatch.setattr(reply_cli, "load_configured_adapter", lambda _config: fake)
    one = Install(tmp_path, fake)
    one.prepare()
    db = init_db(tmp_path / "saf_mcp.sqlite")
    RunStore(db).start("run_1", TENANT, "t1", "ev1")  # so that the tenant is known
    return one


def _known_for_long(install: Install) -> None:
    """As after an approval: the database was in use before the reply, so no record is missing."""
    before = datetime.now(UTC) - timedelta(days=1)
    RestoreState(init_db(_database(install)), lambda: before).restored_at()


def _set(path: Path, table: str, state: str, minutes: int) -> None:
    then = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(f"UPDATE {table} SET state = ?, updated_at = ?", (state, then))  # noqa: S608


@pytest.mark.parametrize(
    ("state", "minutes", "command"),
    [
        (ReplyState.AMBIGUOUS, 1, "reply resolve"),
        (ReplyState.UNKNOWN, 9, "reply check"),
        (ReplyState.SENDING, 9, "reply check"),
        (ReplyState.SENDING, 1, None),  # is being sent
        (ReplyState.SENT, 9, None),
    ],
)
def test_a_reply_is_found_with_the_settings(
    install: Install, capsys: pytest.CaptureFixture[str], state: str, minutes: int, command: str
) -> None:
    _set(install.path.parent / "saf_replies.sqlite", "reply_drafts", state, minutes)
    code, found = report(capsys, "--config", str(install.path))
    assert found["unclear_replies"]["count"] == code == (1 if command else 0)
    if command:
        (one,) = found["needs_a_person"]
        assert (one["ticket_id"], one["reason"]) == ("t1", "unclear_reply")
        assert command in one["settle_with"] and accepted(one["settle_with"].replace("\\", "/"))
        assert "querySrv" not in json.dumps(found)


def test_a_reply_can_be_settled_after_replies_were_switched_off(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    _known_for_long(install)
    path = install.path.parent / "saf_replies.sqlite"
    _set(path, "reply_drafts", ReplyState.SENDING, 30)
    text = install.path.read_text(encoding="utf-8")
    off = json.loads(text) if text.lstrip().startswith("{") else yaml.safe_load(text)
    off["customer_replies"] = {**off["customer_replies"], "enabled": False}
    off["customer_replies"].pop("scripted_approver", None)
    install.path.write_text(yaml.safe_dump(off), encoding="utf-8")
    (one,) = report(capsys, "--config", str(install.path))[1]["needs_a_person"]
    reply = ("--config", str(install.path), "--reply-id", one["id"])
    reply_cli.main(["reply", "check", *reply])
    assert json.loads(capsys.readouterr().out)["state"] == ReplyState.NOT_SENT
    assert report(capsys, "--config", str(install.path))[0] == 0
    assert reply_cli.main(["reply", "cancel", *reply]) != 0
    assert "customer_replies_not_configured" in capsys.readouterr().err


def test_a_check_that_was_stopped_itself_can_be_repeated(
    install: Install, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _known_for_long(install)
    _set(install.path.parent / "saf_replies.sqlite", "reply_drafts", ReplyState.SENDING, 30)
    config = ("--config", str(install.path))
    (one,) = report(capsys, *config)[1]["needs_a_person"]
    check = ["reply", "check", *config, "--reply-id", one["id"]]
    with monkeypatch.context() as stopped:
        stopped.setattr(ReplySender, "_finish", lambda *_: 1 // 0)
        with pytest.raises(ZeroDivisionError):
            reply_cli.main(check)
    capsys.readouterr()
    reply_cli.main(check)
    assert json.loads(capsys.readouterr().out)["state"] == ReplyState.NOT_SENT
    assert report(capsys, *config)[0] == 0


def test_a_damaged_file_of_the_replies_is_named_and_the_rest_is_shown(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    path = install.path.parent / "saf_replies.sqlite"
    for more in install.path.parent.glob("saf_replies.sqlite*"):
        more.unlink()
    path.write_bytes(b"")
    code = cli.main(["health", "--config", str(install.path)])
    out = capsys.readouterr()
    assert code == 2 and path.name in out.err
    assert json.loads(out.out)["problems"] == ["unclear_replies"]


def test_a_reply_is_listed_once_although_its_step_is_open_too(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    path = install.path.parent / "saf_replies.sqlite"
    _set(path, "reply_drafts", ReplyState.AMBIGUOUS, 9)
    with closing(sqlite3.connect(path)) as conn:
        reply_id = conn.execute("SELECT reply_id FROM reply_drafts").fetchone()[0]
    main_db = install.path.parent / "saf_mcp.sqlite"
    with closing(sqlite3.connect(main_db)) as conn, conn:
        conn.execute(
            "INSERT INTO execution_ledger (tenant_id, idempotency_key, step_index, payload_hash, "
            "correlation_id, status, created_at, updated_at) VALUES (?, 'k', 0, 'h', ?, "
            "'AMBIGUOUS', ?, ?)",
            (TENANT, reply_id, _ago(minutes=9), _ago(minutes=9)),
        )
    (one,) = report(capsys, "--config", str(install.path))[1]["needs_a_person"]
    assert "reply resolve" in one["settle_with"]
    where = ("--tenant", TENANT, "--db", str(main_db))
    (one,) = report(capsys, *where)[1]["needs_a_person"]  # also without the settings
    assert (one["id"], one["reason"]) == (reply_id, "unclear_reply")


def test_a_ticket_change_is_found_with_the_settings(
    install: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    path = install.path.parent / "saf_changes.sqlite"
    ChangeStore(path)
    now = datetime.now(UTC).isoformat()
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "INSERT INTO ticket_changes VALUES "
            "('change_1', ?, 't5', '[]', 'v', '[]', ?, NULL, ?, ?, ?)",
            (TENANT, ChangeState.AMBIGUOUS, now, now, now),
        )
    code, found = report(capsys, "--config", str(install.path))
    (one,) = found["needs_a_person"]
    assert (code, one["ticket_id"], one["reason"]) == (1, "t5", "unclear_change")
    assert "change resolve" in one["settle_with"]


def test_a_wrong_call_is_an_error_and_not_a_finding(
    install: Install, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = ("--config", str(install.path))
    assert report(capsys, *config, "--tenant", TENANT)[0] == 2
    assert report(capsys, "--tenant", TENANT)[0] == 2
    assert report(capsys, "--config", str(tmp_path / "missing.yaml"))[0] == 2
    install.path.write_text("mcp: [", encoding="utf-8")
    assert report(capsys, *config)[0] == 2


@pytest.mark.parametrize("cli_module", [reply_cli, change_cli])
def test_a_last_write_that_cannot_be_recorded_is_named(
    install: Install,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    cli_module: Any,
) -> None:
    def locked(*_args: object, **_more: object) -> Any:
        raise LastWriteNotRecordedError("PermissionError")

    monkeypatch.setattr(cli_module, "_Commands", locked)
    name = "reply" if cli_module is reply_cli else "change"
    asked = [name, "check", "--config", str(install.path), f"--{name}-id", "x_1"]
    assert cli_module.main(asked) == 2
    assert json.loads(capsys.readouterr().err)["error"] == "LAST_WRITE_NOT_RECORDED"
