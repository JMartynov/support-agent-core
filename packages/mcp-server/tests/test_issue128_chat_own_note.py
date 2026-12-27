"""G-09 safe restore in the support chat: a note from after the backup is not written again."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, Harness, entry
from saf_adapter_sdk import CanonicalTicketBundle, TransientNetworkError
from saf_core.gateway.gateway import ToolGateway
from saf_mcp_server import engineer_notes, service
from saf_mcp_server.server import build_server
from test_h01_ledger import _propose, _ready
from test_h10_engineer_notes import harness, restarted, save, via


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path, [CLEAN])


def lose_the_database(h: Harness) -> None:
    """The step is gone, as after a restore, and the next version of the program starts."""
    with closing(sqlite3.connect(h.backend.db.path)) as conn:
        conn.execute("DELETE FROM execution_ledger")
        conn.commit()
    path = h.backend.db.path
    path.with_name(path.name + ".last-write").unlink()
    h.backend = h.laptop("laptop_a")
    h.server = build_server(h.backend)


@pytest.fixture
def new_version(monkeypatch: pytest.MonkeyPatch) -> None:
    real = service.correlation_id_for_ticket

    def other(ticket_id: str, last_msg_hash: str, workflow_ver: str = "saf-mcp-note-v2") -> str:
        return real(ticket_id, last_msg_hash, workflow_ver)

    monkeypatch.setattr(service, "correlation_id_for_ticket", other)


def _first_note(h: Harness) -> dict[str, Any]:
    first = _propose(h, _ready(h))
    assert first["status"] == "WRITTEN" and first["already_existed"] is False
    return first


def test_the_note_is_found_whatever_version_wrote_it(
    h: Harness, request: pytest.FixtureRequest
) -> None:
    first = _first_note(h)
    lose_the_database(h)
    request.getfixturevalue("new_version")
    again = _propose(h, _ready(h))
    assert (again["status"], again["already_existed"]) == ("WRITTEN", True)
    assert again["note_id"] == first["note_id"] and h.adapter.post_calls == 1


def test_without_a_restore_the_new_version_writes(
    h: Harness, request: pytest.FixtureRequest
) -> None:
    _first_note(h)
    request.getfixturevalue("new_version")
    assert _propose(h, _ready(h))["already_existed"] is False and h.adapter.post_calls == 2


def test_an_error_of_the_search_stops_the_write(
    h: Harness, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    _first_note(h)
    lose_the_database(h)
    request.getfixturevalue("new_version")
    cid = _ready(h)
    monkeypatch.setattr(ToolGateway, "read_whole_ticket", _no_answer)
    assert _propose(h, cid)["status"] == "FAILED" and h.adapter.post_calls == 1


async def _no_answer(*_args: object) -> tuple[CanonicalTicketBundle, str | None]:
    raise TransientNetworkError("helpdesk did not answer")


def test_another_kind_of_note_does_not_count(h: Harness) -> None:
    """The unattended mode and the other tools write their own notes about the same message."""
    for n, marker in enumerate(["a" * 24, "b" * 32 + ".warn", "c" * 32 + ".eng.0123456789abcdef"]):
        note = entry(f"note_{n}", "internal_note", "x", -0.5)
        own = {**note, "is_agent_action": True, "correlation_id": f"saf-{marker}"}
        h.adapter._tickets["t_clean"].entries.append(own)
    assert _propose(h, _ready(h))["already_existed"] is False and h.adapter.post_calls == 1


# ------------------------------------------------------------------ a note without its marker


def _lose_the_marker(h: Harness, added: str = "") -> None:
    note = h.adapter._tickets["t_clean"].entries[-1]
    note.update(correlation_id=None, body=note["body"] + added)


def _add_unmarked(h: Harness, body: str = "Call logged") -> None:
    """For example of another integration that uses the same account."""
    note = {**entry("crm1", "internal_note", body, -0.5), "is_agent_action": True}
    h.adapter._tickets["t_clean"].entries.append(note)


def test_a_second_engineer_note_with_another_text_is_saved(tmp_path: Path) -> None:
    h = harness(tmp_path, CLEAN)
    save(h, "Cause: DNS.")
    _lose_the_marker(h)
    second = save(h, "Fix: the SRV record was added.")
    assert (second["status"], second["already_existed"]) == ("WRITTEN", False)
    assert h.adapter.post_calls == 2


@pytest.mark.parametrize("added", ["", "\nA line that a colleague added."])
def test_an_unknown_engineer_note_counts_only_with_the_same_text(
    tmp_path: Path, added: str
) -> None:
    h = harness(tmp_path, CLEAN)
    save(h, "Cause: DNS.")
    _lose_the_marker(h, added)
    lose_the_database(h)
    h = via(h, restarted(h))
    assert save(h, "Cause: DNS")["already_existed"] is False  # another text
    again = save(h, "Cause: DNS.")
    assert (again["already_existed"], again["reasons"]) == (True, ["same_note_exists"])
    assert "a note with this text" in again["next_step"] and h.adapter.post_calls == 2


def test_an_unmarked_note_does_not_hold_back_a_warning(tmp_path: Path) -> None:
    h = harness(tmp_path, CLEAN)
    _add_unmarked(h)
    out = save(h, "The customer asks for a refund.")
    assert out["status"] == "HITL_PAUSE" and h.adapter.post_calls == 1


def test_a_draft_note_next_to_an_unclear_one_is_refused_and_not_lost_silently(h: Harness) -> None:
    _add_unmarked(h)
    out = _propose(h, _ready(h))
    assert (out["status"], out["reasons"]) == ("FAILED", ["OWN_NOTE_UNCLEAR"])
    assert "Nothing was written" in out["next_step"] and "by hand" in out["next_step"]
    assert h.adapter.post_calls == 0


def test_a_known_note_without_its_marker_is_not_unclear(
    h: Harness, request: pytest.FixtureRequest
) -> None:
    _first_note(h)
    _lose_the_marker(h)
    request.getfixturevalue("new_version")
    assert _propose(h, _ready(h))["already_existed"] is False and h.adapter.post_calls == 2


def test_every_version_of_the_chat_note_is_listed() -> None:
    """Whoever raises the version adds the old one to ``EARLIER_VERSIONS`` and here."""
    assert (*service.EARLIER_VERSIONS, service.WORKFLOW_VERSION) == ("saf-mcp-note-v1",)


# ------------------------------------------------------------------ the mark inside the text


def _saved_on_one_line(tmp_path: Path, text: str, extra: str = "", **changes: Any) -> Harness:
    """The note as a helpdesk returns it whose text has no line breaks and holds the mark; a
    colleague added a line, so the mark is no longer at its place. Then the ledger is lost."""
    h = harness(tmp_path, CLEAN)
    save(h, text)
    note = h.adapter._tickets["t_clean"].entries[-1]
    shown = f"{note['body']} [ref:{note['correlation_id']}] {extra} Bob: seen"
    note.update({"body": " ".join(shown.split()), "correlation_id": None, **changes})
    lose_the_database(h)
    return via(h, restarted(h))


def test_the_mark_in_the_text_finds_an_engineer_note(tmp_path: Path) -> None:
    h = _saved_on_one_line(tmp_path, "Cause: DNS.")
    again = save(h, "Cause: DNS.")
    assert (again["already_existed"], again["reasons"]) == (True, ["same_note_exists"])
    assert h.adapter.post_calls == 1


def test_a_longer_text_with_the_same_beginning_is_another_note(tmp_path: Path) -> None:
    h = _saved_on_one_line(tmp_path, "Cause: DNS server down")
    assert save(h, "Cause: DNS")["already_existed"] is False and h.adapter.post_calls == 2


@pytest.mark.parametrize(
    "by",
    [
        {"kind": "client", "is_agent_action": False, "author_ref": "contact_a"},
        {"is_agent_action": False, "author_ref": "staff_2"},
    ],
)
def test_the_mark_counts_only_in_a_note_of_our_account(tmp_path: Path, by: dict[str, Any]) -> None:
    h = _saved_on_one_line(tmp_path, "Cause: DNS.", **by)
    assert save(h, "Cause: DNS.")["already_existed"] is False and h.adapter.post_calls == 2


def test_a_mark_that_somebody_copied_into_another_note_does_not_count(tmp_path: Path) -> None:
    """The note then holds two marks: its own and the copied one of the text that is saved now."""
    slot = "saf-" + "c" * 32 + engineer_notes.EngineerNote("Cause: DNS.", ()).slot()
    h = _saved_on_one_line(tmp_path, "Fix: restarted.", f"see [ref:{slot}]")
    assert save(h, "Cause: DNS.")["already_existed"] is False and h.adapter.post_calls == 2
