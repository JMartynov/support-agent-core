"""The demo's step for a run that needs a person, with the core's real store and commands."""

from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_core.human_cases import cli
from saf_core.reliability import AuditTrailWriter
from saf_storage_sqlite import init_db
from saf_testkit.guided import cases, overview, unattended
from saf_testkit.guided.desk import NeedsPerson, Scene, Ticket

TICKET = Ticket("t1", "101", "Export", "Alex", "It stops.")
RAW = {"ticket_id": "t1", "subject": "Export", "status": "open"}


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    config = {
        "mcp": {"tenant_id": "demo", "database": "mcp.sqlite"},
        "human_cases": cases.settings(tmp_path),
    }
    (tmp_path / "saf.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    record = {"action": "made_up", "reasons": [], "approved_by": "nobody"}
    AuditTrailWriter(init_db(tmp_path / "mcp.sqlite")).append("demo", "made_up", record)
    adapter = FakeAdapter(tickets=[RAW])
    monkeypatch.setattr(cli, "load_configured_adapter", lambda _: adapter)

    def notes(ticket_id: str) -> list[str]:
        return [str(e["body"]) for e in adapter._tickets[ticket_id].entries]

    return SimpleNamespace(state=tmp_path, approving=nullcontext, notes=notes)


def test_the_script_sees_one_note_and_leaves_nothing_open(desk: Any) -> None:
    result = unattended.Result(Scene("s", "S", "", ()))
    test = SimpleNamespace(tickets={"a": TICKET}, desk=desk)
    unattended.Acceptance._needs_person(test, NeedsPerson("a"), result)  # type: ignore[arg-type]
    assert result.problems == []
    assert overview.all_clear(overview.report(desk.state))


def test_an_open_case_is_in_the_overview_and_no_script_can_close_it(desk: Any) -> None:
    case = cases.arise(desk, TICKET)
    assert case is not None and case.notice == "TOLD"
    assert "Ticket t1: made up for the demo" in overview.lines(overview.report(desk.state))[0]
    assert cases.settle_as_person(desk, case) == "needs_an_interactive_terminal"
