"""Tickets that need a person: stored once, told once, gone when they are settled."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from core_testkit import TENANT, Harness, rule_based, run_sync, ticket
from saf_adapter_sdk import AuthError, TransientNetworkError
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core.config import SafConfig
from saf_core.human_cases import CaseStore, StoredHumanQueue, cli, load_human_cases_config
from saf_core.human_cases.config import HumanCasesConfig
from saf_core.human_cases.store import NewCase
from saf_core.human_cases.tell import WAYS, TicketNote, tell
from saf_core.reliability import AMBIGUOUS_WRITE_OUTCOME, HumanReviewRequest, StepKey
from saf_core.reliability.audit_trail import AuditTrailWriter
from saf_core.reliability.cli import main as saf_cli
from saf_core.replies.console import Console
from saf_core.replies.store import ReplyStore
from test_h15_person_is_asked import Broken
from test_issue241_run_notes import _an_hour_later as _an_hour_later
from test_issue241_run_notes import lost, settle


class Desk:
    """``saf-cli case`` for the database and the helpdesk of a harness."""

    def __init__(self, h: Harness, monkeypatch: pytest.MonkeyPatch, **section: Any) -> None:
        self.h, self.config = h, h.db.path.parent / "saf.yaml"
        self.section = {"enabled": True, "tell_by": "ticket_note", **section}
        self.write()
        self.store = CaseStore(self.config.parent / "saf_cases.sqlite", TENANT)
        self.said: list[str] = []
        monkeypatch.setattr(cli, "load_configured_adapter", lambda _config: h.adapter)

    def write(self, **core: Any) -> None:
        mcp = {"tenant_id": TENANT, "database": self.h.db.path.name}
        config = {
            "customer_replies": {"database": "replies.sqlite"},
            "human_cases": self.section,
            "mcp": mcp,
            "core": core,
        }
        self.config.write_text(yaml.safe_dump(config), encoding="utf-8")

    def run(self, command: str, *args: str, person: bool = True) -> int:
        self.said.clear()
        console = Console(interactive=lambda: person, write=self.said.append)
        return cli.main(["case", command, "--config", str(self.config), *args], console)

    def update(self) -> dict[str, Any]:
        code = self.run("update", person=False)
        report: dict[str, Any] = json.loads(self.said[0])
        assert code == (2 if report["unreadable"] else int(report["open"] > 0))
        return report

    def notes(self, ticket_id: str) -> list[str]:
        return [body for body in self.h.notes(ticket_id) if "A person is needed" in body]


@pytest.fixture(autouse=True)
def _the_notes_are_old_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "utc_clock", lambda: datetime.now(UTC) + timedelta(minutes=30))


def numbers(report: dict[str, Any]) -> tuple[int, ...]:
    return tuple(report[name] for name in ("new", "settled", "told", "open"))


def test_an_unclear_note_is_one_case_until_it_is_settled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = lost(tmp_path)
    desk = Desk(h, monkeypatch)
    assert numbers(desk.update()) == (1, 0, 1, 1)
    assert numbers(desk.update()) == (0, 0, 0, 1)
    (case,) = desk.store.open_cases()
    (text,) = desk.notes("t_clean")
    assert case.ticket_id == "t_clean" and case.case_id in text
    assert "note settle" not in text  # a forged note could name another command
    assert settle(h, "--missing", case.case_id) == 0
    assert numbers(desk.update()) == (0, 1, 0, 0)


def test_the_list_is_the_one_of_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    h = Harness(tmp_path, [ticket("t1", "Export", "It stops at row 10.")], llm=rule_based())
    desk = Desk(h, monkeypatch)
    h.runner.human_queue = StoredHumanQueue(desk.store)
    broken = Broken(h)
    broken.error = ValueError("FAKE text of a customer")
    h.run("t1", "ev1")
    h.run("t1", "ev2")
    broken.error = None
    desk.update()
    assert desk.run("list") == 0
    cases = {case["case_id"]: case["settle_with"] for case in json.loads(desk.said[0])}
    capsys.readouterr()
    assert saf_cli(["health", "--config", str(desk.config)]) == 1
    health = json.loads(capsys.readouterr().out)
    assert cases == {item["id"]: item["settle_with"] for item in health["needs_a_person"]}
    asked = [case for case in cases if case.startswith("ask-")]
    assert asked and health["questions_of_runs"]["count"] == len(asked)
    assert "FAKE" not in json.dumps(health) + "".join(desk.notes("t1"))


def test_a_case_of_a_run_is_closed_by_a_person_and_can_come_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Harness(tmp_path, [ticket("t1", "Export", "It stops at row 10.")], llm=rule_based())
    desk = Desk(h, monkeypatch)
    h.runner.human_queue = StoredHumanQueue(desk.store)
    broken = Broken(h)
    for round_ in (1, 2):
        broken.error = ValueError("bad data")
        h.run("t1", f"ev{round_}")
        broken.error = None
        desk.update()
        (case,) = [case for case in desk.store.open_cases() if case.source == "run"]
        assert case.round == round_
        assert sum(case.case_id in text for text in desk.notes("t1")) == round_
        assert desk.run("close", "--case", case.case_id, "--by", "staff_12") == 0
        desk.update()
        assert desk.store.find(case.case_id) is None


def test_who_took_and_closed_it_is_in_the_audit_trail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost(tmp_path)
    desk = Desk(h, monkeypatch, tell_by="nothing")
    assert numbers(desk.update()) == (1, 0, 0, 1) and desk.notes("t_clean") == []
    (case,) = desk.store.open_cases()
    who = ("--case", case.case_id, "--by", "staff_12")
    assert desk.run("take", *who, person=False) == 1 and desk.run("take", *who) == 0
    assert desk.run("take", *who) == 1 and "somebody_has_taken" in capsys.readouterr().err
    assert desk.run("close", *who) == 1 and "use_the_command" in capsys.readouterr().err
    audit = AuditTrailWriter(h.db)
    record = audit.records_of(TENANT, "t_clean")[-1]
    assert (record["action"], record["taken_by"]) == ("case_taken", "staff_12")
    assert audit.verify_chain(TENANT).ok


@pytest.mark.parametrize("fault", ["write_timeout_before_commit", "write_timeout_after_commit"])
def test_a_message_without_an_answer_is_never_sent_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str
) -> None:
    desk = Desk(lost(tmp_path), monkeypatch)
    desk.h.adapter.faults.append(fault)
    before = desk.h.adapter.post_calls
    assert desk.update()["told"] == 0
    arrived = fault == "write_timeout_after_commit"
    assert desk.update()["told"] == int(arrived)
    assert desk.update()["open"] == 1  # its own unclear note is no new case
    assert desk.h.adapter.post_calls == before + 1


def test_a_refused_message_is_tried_three_times(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, calls = Desk(lost(tmp_path), monkeypatch), []

    async def refuse(*_: Any, **__: Any) -> None:
        calls.append(1)
        raise AuthError("no")

    monkeypatch.setattr(desk.h.adapter, "add_internal_note", refuse)
    for _ in range(5):
        report = desk.update()
    assert len(calls) == 3 and report["not_told"] == 1


def test_a_helpdesk_that_does_not_answer_is_no_attempt_to_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(lost(tmp_path), monkeypatch)
    find = desk.h.adapter.find_note_by_correlation_id

    async def down(*_: Any) -> None:
        raise TransientNetworkError("down")

    monkeypatch.setattr(desk.h.adapter, "find_note_by_correlation_id", down)
    for _ in range(4):
        assert desk.update()["told"] == 0
    monkeypatch.setattr(desk.h.adapter, "find_note_by_correlation_id", find)
    assert desk.update()["told"] == 1


def test_no_note_while_the_ai_is_switched_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(lost(tmp_path), monkeypatch)
    (tmp_path / "off.yaml").write_text("default: {ai_enabled: false}\n", encoding="utf-8")
    desk.write(kill_switch_file=str(tmp_path / "off.yaml"))
    assert numbers(desk.update()) == (1, 0, 0, 1) and desk.notes("t_clean") == []


def test_nothing_is_closed_when_a_part_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = lost(tmp_path)
    desk = Desk(h, monkeypatch)
    desk.update()
    assert settle(h, "--missing", desk.store.open_cases()[0].case_id) == 0
    (h.db.path.parent / "replies.sqlite").write_text("FAKE no database", encoding="utf-8")
    assert numbers(desk.update()) == (0, 0, 0, 1)


def test_it_is_off_by_default(tmp_path: Path) -> None:
    assert load_human_cases_config(SafConfig()) == HumanCasesConfig(
        database=Path("saf_cases.sqlite")
    )
    (tmp_path / "saf.yaml").write_text("mcp: {tenant_id: t}\n", encoding="utf-8")
    assert cli.main(["case", "update", "--config", str(tmp_path / "saf.yaml")]) == 1
    assert not (tmp_path / "saf_cases.sqlite").exists()


def test_the_way_to_tell_is_a_known_name() -> None:
    names = HumanCasesConfig.model_json_schema()["properties"]["tell_by"]["enum"]
    assert set(names) == {"nothing", *WAYS}


def _asks_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Harness, Desk, Broken]:
    h = Harness(tmp_path, [ticket("t1", "Export", "It stops at row 10.")], llm=rule_based())
    desk = Desk(h, monkeypatch)
    h.runner.human_queue = StoredHumanQueue(desk.store)
    return h, desk, Broken(h)


def test_a_ticket_that_stays_unreadable_gets_one_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Our note changes the ticket, which brings a new event, which fails again."""
    h, desk, broken = _asks_again(tmp_path, monkeypatch)
    for version in range(5):
        broken.error = ValueError("bad data")
        for _ in range(3):
            h.run("t1", f"ev-{version}")
        broken.error = None
        report = desk.update()
    assert report["open"] > 1 and report["not_told"] == 0
    assert len(desk.notes("t1")) == 1


def test_the_other_cases_of_a_ticket_are_told_when_the_first_is_over(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(lost(tmp_path), monkeypatch)
    desk.update()
    queue = StoredHumanQueue(desk.store)
    request = HumanReviewRequest(StepKey(TENANT, "k" * 64, 0), "c", "ANSWER_UNVERIFIED", "t_clean")
    run_sync(queue.queue_for_human_approval(request))
    assert desk.update()["told"] == 0
    (note,) = [case for case in desk.store.open_cases() if case.source == "check"]
    assert settle(desk.h, "--missing", note.case_id) == 0
    assert desk.update()["told"] == 1 and len(desk.notes("t_clean")) == 2


def test_a_problem_without_a_ticket_is_not_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Harness(tmp_path, [ticket("t1", "Export", "It stops.")], llm=rule_based())
    desk = Desk(h, monkeypatch)
    record = {"llm_calls": 1, "action": "HITL_PAUSE", "outcome": "SUCCEEDED"}
    AuditTrailWriter(h.db).append(TENANT, "HITL_PAUSE", {**record, "kb_found": 0, "kb_readable": 0})
    assert desk.run("update", person=False) == 1
    assert json.loads(desk.said[0])["problems"] == ["empty_searches"]


def test_old_messages_without_an_answer_do_not_block_new_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(lost(tmp_path), monkeypatch, most_told_per_run=1)
    desk.h.adapter.faults.append("write_timeout_before_commit")
    desk.update()
    queue = StoredHumanQueue(desk.store)
    for number, name in enumerate(("t_gone", "t_other", "t_gone_too")):
        key = StepKey(TENANT, f"{number}" * 64, 0)
        run_sync(queue.queue_for_human_approval(HumanReviewRequest(key, "c", "OTHER", name)))
    for _ in range(12):
        report = desk.update()
    attempts = {case.ticket_id: case.attempts for case in desk.store.open_cases()}
    assert attempts["t_gone"] == attempts["t_gone_too"] == 3 and report["open"] == 4


def test_nothing_is_taken_without_a_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    desk = Desk(lost(tmp_path), monkeypatch, tell_by="nothing")
    desk.update()
    (case,) = desk.store.open_cases()
    assert desk.run("take", "--case", case.case_id, "--by", "4111111111111111") == 1
    assert "opaque_staff_id" in capsys.readouterr().err
    (case,) = desk.store.open_cases()
    assert case.taken_by is None


def test_a_locked_file_does_not_change_the_result_of_a_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h, desk, broken = _asks_again(tmp_path, monkeypatch)

    def locked(*_: Any) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(desk.store, "open", locked)
    request = HumanReviewRequest(StepKey(TENANT, "k", 0), "c", AMBIGUOUS_WRITE_OUTCOME, "t1")
    run_sync(StoredHumanQueue(desk.store).queue_for_human_approval(request))
    broken.error = None
    assert h.run("t1", "ev1").outcome == "SUCCEEDED"


def test_the_same_note_unclear_once_more_is_told_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(lost(tmp_path), monkeypatch)
    desk.update()
    (case,) = desk.store.open_cases()
    assert settle(desk.h, "--missing", case.case_id) == 0
    desk.update()
    desk.h.adapter.faults.append("write_timeout_before_commit")
    desk.h.run("t_clean", "ev2")
    report = desk.update()
    assert (report["new"], report["told"], desk.store.open_cases()[0].round) == (1, 1, 2)


def test_a_run_without_an_end_stays_until_a_person_closes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    h = Harness(tmp_path, [ticket("t1", "Export", "It stops.")], llm=rule_based())
    desk = Desk(h, monkeypatch)
    h.run("t1", "ev1")
    conn = h.db.connect()
    started = (datetime.now(UTC) - timedelta(days=6)).isoformat()
    conn.execute(
        "INSERT INTO workflow_runs (run_id, tenant_id, ticket_id, trigger_event_id, fsm_state,"
        " started_at) VALUES ('run_x', ?, 't1', 'ev_x', 'INGEST', ?)",
        (TENANT, started),
    )
    conn.close()
    assert desk.update()["open"] == 1
    monkeypatch.setattr(cli, "utc_clock", lambda: datetime.now(UTC) + timedelta(days=3))
    assert numbers(desk.update()) == (0, 0, 0, 1)
    assert desk.run("close", "--case", "run_x", "--by", "staff_12") == 0
    assert desk.update()["open"] == 0


def test_our_note_keeps_a_prepared_reply_valid(tmp_path: Path) -> None:
    adapter = FakeAdapter(tickets=[ticket("t1", "Export", "It stops at row 10.")])
    replies = ReplyStore(tmp_path / "replies.sqlite")
    store = CaseStore(tmp_path / "cases.sqlite", TENANT)
    store.open(NewCase("run_1", "t1", "set_aside"), "check", datetime.now(UTC))
    before = run_sync(adapter.get_ticket_version("t1"))
    way = TicketNote(adapter, TENANT, replies)
    assert run_sync(tell(store, way, store.open_cases(), 10)) == 1
    after = run_sync(adapter.get_ticket_version("t1"))
    assert before != after and after in replies.after_own_notes(TENANT, "t1", before)


def test_a_told_ticket_with_many_cases_does_not_block_another_ticket(tmp_path: Path) -> None:
    adapter = FakeAdapter(tickets=[ticket(name, "Export", "It stops.") for name in ("t1", "t2")])
    store = CaseStore(tmp_path / "cases.sqlite", TENANT)
    way, now = TicketNote(adapter, TENANT), datetime.now(UTC)
    store.open(NewCase("first", "t1", "set_aside"), "check", now)
    run_sync(tell(store, way, store.open_cases(), 2))
    store.open(NewCase("other", "t2", "set_aside"), "check", now + timedelta(minutes=1))
    for number in range(5):
        new = NewCase(f"more_{number}", "t1", "set_aside")
        store.open(new, "check", now + timedelta(minutes=2 + number))
    assert run_sync(tell(store, way, store.open_cases(), 2)) == 1
    assert next(c for c in store.open_cases() if c.case_id == "other").notice == "TOLD"
