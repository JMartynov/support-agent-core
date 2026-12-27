"""Issue #67: a person records that a chat note never arrived; only then another one is written."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from mcp_testkit import REF, Harness, run_sync
from saf_core.reliability import note_cli
from saf_core.reliability.cli import main as saf_cli
from saf_core.reliability.note_cli import TOOL, main
from saf_core.replies.cli import Console
from saf_mcp_server import engineer_notes
from test_h10_engineer_notes import harness, result, save


def lost_note(tmp_path: Path) -> Harness:
    h = harness(tmp_path, faults=["write_timeout_before_commit"])
    save(h, "First.")
    window = run_sync(h.adapter.get_capabilities()).reconcile_window_sec
    h.backend.now = lambda: REF + timedelta(seconds=window + 1)
    assert result(save(h, "Second."))[1] == ["earlier_engineer_note_open"]
    assert statuses(h) == ["AMBIGUOUS"]
    return h


def statuses(h: Harness) -> list[str]:
    return [r["status"] for r in h.rows("SELECT status FROM execution_ledger ORDER BY rowid")]


def settle(h: Harness, ticket: str = "t_clean", by: str = "staff_12", **console: object) -> int:
    ask: Callable[[str], str] = lambda _prompt: str(console.get("answer", ticket))  # noqa: E731
    person = bool(console.get("person", True))
    args = ["note", "absent", "--tenant", h.backend.auth.tenant_id, "--ticket", ticket]
    terminal = Console(interactive=lambda: person, ask=ask)
    return main([*args, "--by", by, "--db", str(h.backend.db.path)], terminal)


@pytest.fixture(autouse=True)
def _an_hour_later(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(note_cli, "_now", lambda: datetime.now(UTC) + timedelta(hours=1))


def test_a_missing_note_no_longer_blocks(tmp_path: Path) -> None:
    h = lost_note(tmp_path)
    posts = h.adapter.post_calls
    assert settle(h) == 0
    assert statuses(h) == ["FAILED"] and h.adapter.post_calls == posts
    rows = h.rows("SELECT * FROM audit_trail_decisions WHERE decision_type = 'note_settled'")
    before, after = [json.loads(row["decision_json"]) for row in rows]
    assert (before["ticket_id"], before["approved_by"]) == ("t_clean", "staff_12")
    assert (before["action"], before["ledger_status"]) == ("note_absent", "AMBIGUOUS")
    assert (after["action"], after["ledger_status"]) == ("note_absent_recorded", "FAILED")
    assert save(h, "Second.")["status"] == "WRITTEN"
    assert save(h, "First.")["status"] == "WRITTEN"
    assert len(h.notes("t_clean")) == 2


def test_the_person_sees_which_note_to_look_for(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost_note(tmp_path)
    (row,) = h.rows("SELECT correlation_id FROM execution_ledger")
    assert settle(h) == 0
    said = capsys.readouterr().out
    assert "Note 1 of 1: written 20" in said and f"marker {row['correlation_id']}" in said


def test_a_note_that_was_just_written_is_not_declared_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost_note(tmp_path)
    (row,) = h.rows("SELECT updated_at FROM execution_ledger")
    tried = datetime.fromisoformat(row["updated_at"])
    monkeypatch.setattr(note_cli, "_now", lambda: tried + timedelta(minutes=4))
    assert settle(h) == 1 and statuses(h) == ["AMBIGUOUS"]
    assert "note_is_younger_than_5_minutes" in capsys.readouterr().err
    monkeypatch.setattr(note_cli, "_now", lambda: tried + timedelta(minutes=6))
    assert settle(h) == 0


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"person": False}, "needs_an_interactive_terminal"),
        ({"answer": "yes"}, "not_confirmed"),
        ({"ticket": "t_other"}, "no_note_to_settle"),
        ({"by": "Jane Doe"}, "by_must_be_an_opaque_staff_id"),
    ],
)
def test_nothing_changes_without_a_check(
    tmp_path: Path, changed: dict[str, str], reason: str, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost_note(tmp_path)
    assert settle(h, **changed) == 1
    assert reason in capsys.readouterr().err and statuses(h) == ["AMBIGUOUS"]


def test_the_command_is_part_of_saf_cli(tmp_path: Path) -> None:
    missing = str(tmp_path / "none.sqlite")
    args = ["note", "absent", "--tenant", "t", "--ticket", "1", "--by", "s1", "--db", missing]
    assert saf_cli(args) == 2 and not Path(missing).exists()
    assert TOOL == engineer_notes.TOOL_NAME
