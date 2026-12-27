"""H-22: the owner and the last staff activity when a ticket is opened."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mcp_testkit import AUTH, Harness, entry, run_sync, ticket
from saf_core.config import load_config
from saf_mcp_server.auth import McpConfigError, load_mcp_section
from saf_mcp_server.staff_activity import staff_activity

COLLEAGUE = "A colleague wrote on this ticket 12 minutes ago. Tell the engineer first."
SOMEBODY = (
    "Somebody of the staff (a colleague or the engineer) wrote on this ticket 12 minutes ago. "
    "Tell the engineer first."
)
OWN_HEADER_NOTE = {**entry("n1", "internal_note", "Our finding.", -0.1), "is_agent_action": True}


def opened(
    tmp_path: Path, *entries: dict[str, Any], me: str | None = "staff_1", **more: Any
) -> Any:
    h = Harness(tmp_path, [ticket("t1", "Printer", "It is broken.", entries=entries, **more)])
    h.backend.auth = AUTH.model_copy(update={"staff_ref": me})
    bundle = h.ok("read_ticket:messages", {"ticket_id": "t1"})
    return dict(bundle["staff_activity"])


def by(author: str | None, kind: str = "staff", hours: float = -0.2) -> dict[str, Any]:
    return {**entry("s1", kind, "I am looking at it.", hours), "author_ref": author}


@pytest.mark.parametrize(
    ("author", "me", "written_by", "hint"),
    [
        ("staff_2", "staff_1", "colleague", COLLEAGUE),
        ("staff_1", "staff_1", "you", None),
        ("staff:staff_1", "staff_1", "you", None),
        ("staff_2", None, "unknown", SOMEBODY),
        (None, "staff_1", "unknown", SOMEBODY),
    ],
)
@pytest.mark.parametrize(("kind", "shown"), [("staff", "reply"), ("internal_note",) * 2])
def test_recent_activity_gives_a_hint(
    tmp_path: Path, author: str, me: str, written_by: str, hint: str, kind: str, shown: str
) -> None:
    found = opened(tmp_path, by(author, kind), me=me, assigned_staff_ref="staff_2")
    assert found["owner"] == ("colleague" if me else "somebody")
    assert (found["last_entry"], found["written_by"], found["hint"]) == (shown, written_by, hint)
    assert found["last_entry_at"] is not None


def test_older_activity_is_shown_without_a_hint(tmp_path: Path) -> None:
    found = opened(tmp_path, by("staff_2", hours=-1.5))
    assert (found["last_entry"], found["hint"]) == ("reply", None)


@pytest.mark.parametrize(
    "not_a_person",
    [
        OWN_HEADER_NOTE,
        {**by("staff_2"), "is_auto_reply": True},
        by("system", "internal_note"),
        entry("c2", "client", "Hi", -0.1),
    ],
)
def test_what_no_colleague_wrote_does_not_count(
    tmp_path: Path, not_a_person: dict[str, Any]
) -> None:
    found = opened(tmp_path, not_a_person)
    assert (found["last_entry"], found["last_entry_at"], found["hint"]) == (
        "none_found",
        None,
        None,
    )
    assert found["owner"] == "none"


def test_a_colleague_before_our_own_note_is_still_shown(tmp_path: Path) -> None:
    assert opened(tmp_path, by("staff_2"), OWN_HEADER_NOTE)["hint"] == COLLEAGUE


def test_a_later_entry_of_the_engineer_does_not_hide_the_colleague(tmp_path: Path) -> None:
    mine = {**by("staff_1", hours=-0.1), "entry_id": "s2"}
    found = opened(tmp_path, by("staff_2"), mine)
    assert (found["written_by"], found["hint"]) == ("you", COLLEAGUE)


def test_a_reply_that_was_sent_from_here_does_not_count(tmp_path: Path) -> None:
    sent = {**by(None, hours=-0.1), "entry_id": "msg:77"}
    h = Harness(tmp_path, [ticket("t1", "Printer", "Broken.", entries=[by("staff_2"), sent])])
    records = SimpleNamespace(sent_messages=lambda ticket_id: ("77",) if ticket_id == "t1" else ())
    h.backend.replies = SimpleNamespace(records=records)  # type: ignore[assignment]
    found = staff_activity(h.backend, run_sync(h.adapter.get_ticket_bundle("t1")))
    assert (found.written_by, found.hint) == ("colleague", COLLEAGUE)


def test_entries_that_were_not_read_are_not_denied(tmp_path: Path) -> None:
    assert opened(tmp_path, older_entries_omitted=3)["last_entry"] == "unknown"


def test_neither_the_author_nor_the_owner_is_named(tmp_path: Path) -> None:
    assert "staff_77" not in str(opened(tmp_path, by("staff_77"), assigned_staff_ref="staff_77"))


@pytest.mark.parametrize(
    ("field", "ref", "owner"),
    [("assigned_staff_ref", "staff_1", "you"), ("assigned_team_ref", "4", "team")],
)
def test_the_owner_can_be_the_engineer_or_a_team(
    tmp_path: Path, field: str, ref: str, owner: str
) -> None:
    assert opened(tmp_path, **{field: ref})["owner"] == owner


def test_the_time_is_configurable(tmp_path: Path) -> None:
    path = tmp_path / "saf.yaml"

    def section(line: str) -> Any:
        path.write_text(f"adapter:\n  plugin: x\nmcp:\n  tenant_id: t\n{line}", encoding="utf-8")
        return load_mcp_section(load_config(path))

    assert section("").colleague_recent_min == 60
    assert section("  colleague_recent_min: 15\n").colleague_recent_min == 15
    with pytest.raises(McpConfigError):
        section("  colleague_recent_min: 0\n")
