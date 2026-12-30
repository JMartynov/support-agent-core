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
from core_testkit import TENANT
from h07_testkit import reply_ticket
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core.changes import cli as change_cli
from saf_core.changes.models import ChangeState
from saf_core.changes.store import ChangeStore
from saf_core.fsm.persistence import RunStore
from saf_core.reliability import cli, needs_person, note_cli, run_notes
from saf_core.replies import cli as reply_cli
from saf_core.replies.models import ReplyState
from saf_storage_sqlite import init_db
from test_h07_cli import Install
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
    """The command as a person copies it, without the remark in brackets."""
    program, *args = shlex.split(command.split(" (")[0].replace("|not-delivered", ""))
    parser = PARSERS.get(args[0])
    parsed = parser().parse_args(args[1:]) if parser else cli._parser().parse_args(args)
    return program == "saf-cli" and parsed is not None


def chat_note(
    site: Site, status: str, tool: str = "save_engineer_note", ended: bool = True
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
    row |= {"correlation_id": "saf-1234", "status": status, **times}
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
    site.run(ticket_id="t3", trigger_event_id="ev1", started_at=_ago(minutes=20), finished_at=None)
    key = "b" * 64
    row = {"tenant_id": TENANT, "idempotency_key": key, "step_index": 0, "payload_hash": "h"}
    times = {"created_at": _ago(minutes=10), "updated_at": _ago(minutes=10)}
    row |= {"correlation_id": f"saf-{key[:24]}", "status": "PENDING", **times}
    site.insert("execution_ledger", row)
    (one,) = listed(site)
    assert (one["ticket_id"], one["possible_tickets"]) == (None, ["t3"])
    assert "--ticket TICKET_ID" in one["settle_with"]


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
    site.run(**event)
    assert listed(site) == [] and site.health()[0] == 0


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
