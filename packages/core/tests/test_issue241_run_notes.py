"""Issue #241: a person settles the note of an automatic run whose outcome stayed open."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import TENANT, Harness
from saf_core.reliability import run_notes
from saf_core.reliability.audit_trail import AuditTrailWriter
from saf_core.reliability.cli import main as saf_cli
from saf_core.reliability.note_cli import main
from saf_core.replies.cli import Console
from test_t12_fsm_ledger import harness, ledger

KEY_B = "saf-" + "b" * 24  # the marker of the step with the key "bbb…"
CLOCK = "saf_core.reliability.run_notes._now"


@pytest.fixture(autouse=True)
def _an_hour_later(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run_notes, "_now", lambda: datetime.now(UTC) + timedelta(hours=1))


def lost(tmp_path: Path) -> Harness:
    h, _clock, _queue = harness(tmp_path, ["write_timeout_before_commit"])
    h.runner.ledger.clock = lambda: datetime.now(UTC)
    assert h.run("t_clean").outcome in ("AMBIGUOUS", "FAILED")
    return h


def change(h: Harness, sql: str, *values: object) -> None:
    conn = h.db.connect("ledger")
    try:
        conn.execute(sql, values)
    finally:
        conn.close()


def note(h: Harness, *args: str, answer: str | None = None, person: bool = True) -> int:
    said = [] if answer is None else [answer]

    def ask(_prompt: str) -> str:
        if said:
            return said[0]
        return args[args.index("--marker") + 1][-6:]

    console = Console(interactive=lambda: person, ask=ask)
    return main(["note", *args, "--tenant", TENANT, "--db", str(h.db.path)], console)


def opened(h: Harness, capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    capsys.readouterr()
    assert note(h, "open", person=False) == 0  # looking needs no person
    return list(json.loads(capsys.readouterr().out))


def settle(h: Harness, saw: str, marker: str, **how: Any) -> int:
    return note(h, "settle", "--marker", marker, saw, "--by", how.pop("by", "staff_12"), **how)


def states(h: Harness) -> list[object]:
    return [row["status"] for row in ledger(h)]


def test_a_missing_note_is_written_at_the_next_event(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost(tmp_path)
    (one,) = opened(h, capsys)
    assert (one["ticket_id"], one["state"]) == ("t_clean", "AMBIGUOUS")
    posts = h.adapter.post_calls
    assert settle(h, "--missing", one["marker"]) == 0
    assert states(h) == ["FAILED"] and h.adapter.post_calls == posts
    assert opened(h, capsys) == []
    assert h.run("t_clean", "ev2").outcome == "SUCCEEDED" and len(h.notes("t_clean")) == 1


def test_a_note_that_is_there_is_never_written_again(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost(tmp_path)
    (one,) = opened(h, capsys)
    posts = h.adapter.post_calls
    assert settle(h, "--found", one["marker"]) == 0
    assert states(h) == ["SUCCEEDED"]
    again = h.run("t_clean", "ev2")
    assert again.outcome == "SUCCEEDED" and again.already_existed
    assert h.adapter.post_calls == posts


@pytest.mark.parametrize(("saw", "state"), [("found", "SUCCEEDED"), ("missing", "FAILED")])
def test_both_steps_are_in_the_audit_trail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], saw: str, state: str
) -> None:
    h = lost(tmp_path)
    (one,) = opened(h, capsys)
    assert settle(h, f"--{saw}", one["marker"]) == 0
    audit = AuditTrailWriter(h.db)
    before, after = audit.records_of(TENANT, "t_clean")[-2:]
    assert before["decision_type"] == after["decision_type"] == "note_settled"
    assert (before["action"], before["ledger_status"]) == (f"note_{saw}", "AMBIGUOUS")
    assert (after["action"], after["ledger_status"]) == (f"note_{saw}_recorded", state)
    assert before["approved_by"] == "staff_12" and before["correlation_id"] == one["marker"]
    assert audit.verify_chain(TENANT).ok


@pytest.mark.parametrize(
    ("how", "reason"),
    [
        ({"person": False}, "needs_an_interactive_terminal"),
        ({"answer": "yes"}, "not_confirmed"),
        ({"answer": ""}, "not_confirmed"),
        ({"by": "Jane Doe"}, "by_must_be_an_opaque_staff_id"),
        ({"marker": "saf-other"}, "no_note_to_settle"),
    ],
)
def test_nothing_changes_without_a_person_who_looked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], how: dict[str, Any], reason: str
) -> None:
    h = lost(tmp_path)
    (one,) = opened(h, capsys)
    assert settle(h, "--missing", how.pop("marker", one["marker"]), **how) == 1
    assert reason in capsys.readouterr().err and states(h) == ["AMBIGUOUS"]


@pytest.mark.parametrize(
    ("state", "column"), [("PENDING", "lease_expires_at"), ("RECONCILING", "reconcile_deadline_at")]
)
def test_a_crashed_run_can_be_settled_but_not_one_that_is_going_on(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], state: str, column: str
) -> None:
    h = lost(tmp_path)
    end = datetime.now(UTC) + timedelta(hours=2)
    sql = f"UPDATE execution_ledger SET status = ?, {column} = ?"  # noqa: S608 - constants
    change(h, sql, state, end.isoformat())
    assert opened(h, capsys) == []
    change(h, sql, state, (end - timedelta(hours=2)).isoformat())
    (one,) = opened(h, capsys)
    assert one["state"] == state
    assert settle(h, "--missing", one["marker"]) == 0 and states(h) == ["FAILED"]


def test_without_an_audit_record_the_tickets_of_that_time_are_named(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost(tmp_path)
    # a step that no record names, as after a crash
    key = "b" * 64
    change(h, "UPDATE execution_ledger SET idempotency_key = ?, correlation_id = ?", key, KEY_B)
    (one,) = opened(h, capsys)
    assert one["ticket_id"] is None and one["possible_tickets"] == ["t_clean"]
    for wrong, reason in (([], "use_--ticket"), (["--ticket", "t_other"], "not_a_ticket_of")):
        assert note(h, "settle", "--marker", KEY_B, "--missing", "--by", "s1", *wrong) == 1
        assert reason in capsys.readouterr().err and states(h) == ["AMBIGUOUS"]
    right = ["--ticket", "t_clean"]
    assert note(h, "settle", "--marker", KEY_B, "--missing", "--by", "s1", *right) == 0
    settled = AuditTrailWriter(h.db).records_of(TENANT, "t_clean")[-2:]
    assert [r["correlation_id"] for r in settled] == [KEY_B, KEY_B]


def test_a_known_ticket_cannot_be_replaced(tmp_path: Path) -> None:
    h = lost(tmp_path)
    (marker,) = (r["correlation_id"] for r in h.rows("SELECT correlation_id FROM execution_ledger"))
    args = ["settle", "--marker", str(marker), "--found", "--by", "s1", "--ticket", "t_other"]
    assert note(h, *args) == 1 and states(h) == ["AMBIGUOUS"]


def test_a_fresh_note_must_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost(tmp_path)
    monkeypatch.setattr(CLOCK, lambda: datetime.now(UTC) + timedelta(minutes=4))
    (one,) = opened(h, capsys)
    assert settle(h, "--missing", one["marker"]) == 1 and states(h) == ["AMBIGUOUS"]
    assert "note_is_younger_than_5_minutes" in capsys.readouterr().err


def test_a_step_that_moved_while_the_person_looked_stays(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The same status is not enough: it may be leased again and be writing at this moment."""
    h = lost(tmp_path)
    (one,) = opened(h, capsys)

    def ask(_prompt: str) -> str:
        change(h, "UPDATE execution_ledger SET updated_at = ?", datetime.now(UTC).isoformat())
        return str(one["marker"])[-6:]

    args = ["note", "settle", "--marker", one["marker"], "--missing", "--by", "s1"]
    console = Console(interactive=lambda: True, ask=ask)
    assert main([*args, "--tenant", TENANT, "--db", str(h.db.path)], console) == 1
    assert states(h) == ["AMBIGUOUS"]
    (*_, last) = AuditTrailWriter(h.db).records_of(TENANT, "t_clean")
    assert last["action"] == "note_missing_not_recorded"


def test_the_markers_of_the_chat_replies_and_changes_are_not_ours(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = lost(tmp_path)
    for marker in ("saf-" + "a" * 32, "reply_0123", "change_0123"):
        change(h, "UPDATE execution_ledger SET correlation_id = ?", marker)
        assert opened(h, capsys) == []


def test_it_is_part_of_saf_cli(tmp_path: Path) -> None:
    missing = str(tmp_path / "none.sqlite")
    assert saf_cli(["note", "open", "--tenant", "t", "--db", missing]) == 2
    both = ["note", "settle", "--marker", "m", "--found", "--missing", "--by", "s"]
    assert saf_cli([*both, "--tenant", "t", "--db", missing]) == 2
