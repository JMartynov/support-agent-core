"""Issue #103: state, due time and automatic mails, as the adapter tells them."""

from __future__ import annotations

from pathlib import Path

from mcp_testkit import Harness, entry, ticket

READ = "read_ticket:messages"


def test_state_due_time_and_automatic_mails(tmp_path: Path) -> None:
    away = {**entry("away", "client", "I am out of office.", -1), "is_auto_reply": True}
    raw = ticket("t1", "Door", "It is broken.", entries=[away])
    given = {"state": "open", "due_at": "2026-12-24T09:00:00Z"}
    seen = Harness(tmp_path, [{**raw, **given}]).ok(READ, {"ticket_id": "t1"})
    assert (seen["state"], seen["due_at"]) == ("open", "2026-12-24T09:00:00Z")
    assert seen["automatic_entry_ids"] == ["away"]


def test_a_helpdesk_that_does_not_tell(tmp_path: Path) -> None:
    seen = Harness(tmp_path, [ticket("t1", "Door", "Broken.")]).ok(READ, {"ticket_id": "t1"})
    assert (seen["state"], seen["due_at"], seen["automatic_entry_ids"]) == (None, None, [])
