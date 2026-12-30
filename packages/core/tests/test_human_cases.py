"""Tickets that need a person: stored once, told once, gone when they are settled."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from core_testkit import TENANT, Harness, rule_based, ticket
from saf_adapter_sdk import AuthError, TransientNetworkError
from saf_core.config import SafConfig
from saf_core.human_cases import CaseStore, StoredHumanQueue, cli, load_human_cases_config
from saf_core.human_cases.config import HumanCasesConfig
from saf_core.human_cases.tell import WAYS
from saf_core.reliability.audit_trail import AuditTrailWriter
from saf_core.reliability.cli import main as saf_cli
from saf_core.replies.console import Console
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
    assert any(name.startswith("ask-") for name in cases)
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
