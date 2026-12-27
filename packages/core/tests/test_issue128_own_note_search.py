"""G-09 safe restore: the first note after a restore is not a repetition of an earlier one."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import AUTH, REF, Harness, When, entry, run_sync, ticket
from saf_adapter_sdk import CanonicalTicketBundle, TransientNetworkError
from saf_core import AgentRunner, AuthContext, RunOutcome
from saf_core.fsm import ledger_write
from saf_storage_sqlite import init_db

BODY = "Connecting with an SRV string fails: querySrv ENOTFOUND."


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    return Harness(tmp_path, [ticket("t1", "Cannot connect", BODY)])


def restore(h: Harness, copy: Path) -> None:
    """The backup in the place of the database, and a new start of the program."""
    for name in ("", "-wal", "-shm"):
        h.db.path.with_name(h.db.path.name + name).unlink(missing_ok=True)
    shutil.copy(copy, h.db.path)
    h.runner = AgentRunner(h.adapter, init_db(h.db.path), h.core, h.llm)


def backup(h: Harness) -> Path:
    copy = h.db.path.with_name("backup.db")
    with closing(h.db.connect()) as source, closing(sqlite3.connect(copy)) as target:
        source.backup(target)
    return copy


def new_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ledger_write, "WORKFLOW_VERSION", "mode_a.internal_note.v2")


def entries(h: Harness) -> list[dict[str, Any]]:
    return h.adapter._tickets["t1"].entries


def reported(out: RunOutcome) -> tuple[str, str | None, bool]:
    return out.outcome, out.note_id, out.already_existed


def test_a_note_from_after_the_backup_is_found_also_by_a_newer_program(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = backup(h)
    first = h.run("t1")
    restore(h, copy)
    new_version(monkeypatch)
    again = h.run("t1", "ev2")
    assert reported(again) == ("SUCCEEDED", first.note_id, True)
    assert h.adapter.post_calls == 1
    assert reported(h.run("t1", "ev3")) == ("SUCCEEDED", first.note_id, True)  # now it knows


def test_without_a_restore_a_new_workflow_writes_a_new_note(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h.run("t1")
    new_version(monkeypatch)
    assert not h.run("t1", "ev2").already_existed and h.adapter.post_calls == 2


def test_a_note_that_the_backup_knows_does_not_stop_a_new_workflow(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h.run("t1")
    copy = backup(h)
    h.db.path.with_name(h.db.path.name + ".last-write").unlink()
    restore(h, copy)
    new_version(monkeypatch)
    assert not h.run("t1", "ev2").already_existed and h.adapter.post_calls == 2


def test_an_error_of_the_search_stops_the_write(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = backup(h)
    h.run("t1")
    restore(h, copy)
    new_version(monkeypatch)
    real, reads = h.adapter.get_ticket_bundle, []

    async def second_read_fails(ticket_id: str) -> CanonicalTicketBundle:
        reads.append(ticket_id)
        if len(reads) == 2:
            raise TransientNetworkError("helpdesk did not answer")
        return await real(ticket_id)

    monkeypatch.setattr(h.adapter, "get_ticket_bundle", second_read_fails)
    out = h.run("t1", "ev2")
    assert out.outcome == "FAILED" and h.adapter.post_calls == 1
    assert h.run("t1", "ev3").already_existed and h.adapter.post_calls == 1


def _own_note(n: int, hours: float, **extra: Any) -> dict[str, Any]:
    note = entry(f"note_{n}", "internal_note", "x", When(hours, "bot_fake"))
    marker = "saf-" + f"{n:024x}"
    return {**note, "is_agent_action": True, "correlation_id": marker, **extra}


@pytest.mark.parametrize(
    ("note", "counts"),
    [
        (_own_note(1, -1), True),
        (_own_note(1, -1, correlation_id="other-1"), False),  # not a marker of this program
        (_own_note(1, -2), True),  # the same second as the message: not known to be older
        (_own_note(1, -3), False),  # about an earlier message
        (_own_note(1, -1, is_agent_action=False, author_ref="staff_2"), False),
        (_own_note(1, -1, correlation_id="saf-" + "a" * 32), False),  # of the support chat
        (_own_note(1, -1, correlation_id="saf-" + "a" * 32 + ".eng.b1"), False),
    ],
)
def test_which_unknown_note_counts_as_the_answer(
    tmp_path: Path, note: dict[str, Any], counts: bool
) -> None:
    h = Harness(tmp_path, [ticket("t1", "Cannot connect", BODY, entries=[note])])
    entries(h).sort(key=lambda e: e["created_at"])
    out = h.run("t1")
    assert (out.already_existed, h.adapter.post_calls) == (counts, 0 if counts else 1)


def test_a_note_without_a_marker_that_this_database_knows_does_not_count(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A helpdesk can lose the marker, for example when a colleague adds a line below it."""
    first = h.run("t1")
    entries(h)[-1].update(correlation_id=None, entry_id=f"note:{first.note_id}")
    new_version(monkeypatch)
    assert not h.run("t1", "ev2").already_existed and h.adapter.post_calls == 2


def test_an_unknown_note_without_a_marker_stops_the_run_with_a_reason(tmp_path: Path) -> None:
    """It can be the lost answer or a note of another integration with the same account."""
    note = _own_note(1, -1, correlation_id=None)
    h = Harness(tmp_path, [ticket("t1", "Cannot connect", BODY, entries=[note])])
    out = h.run("t1")
    assert (out.outcome, out.error_code) == ("FAILED", "OWN_NOTE_UNCLEAR")
    assert h.adapter.post_calls == 0
    entries(h).append(_own_note(2, -0.5))  # the marker decides, also next to an unclear note
    assert h.run("t1", "ev2").already_existed and h.adapter.post_calls == 0


def _edited(h: Harness, *more: str) -> None:
    """osTicket gives an edited entry a new id; the mark is only in the text."""
    note = entries(h)[-1]
    marks = [f"[ref:{mark}]" for mark in (note["correlation_id"], *more)]
    text = " ".join([note["body"], *marks, "Bob: seen"])
    note.update(correlation_id=None, entry_id="note_99", body=text)


def test_a_known_mark_in_the_text_tells_the_note_although_its_id_changed(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    h.run("t1")
    _edited(h)
    new_version(monkeypatch)
    out = h.run("t1", "ev2")
    assert (out.outcome, out.already_existed, h.adapter.post_calls) == ("SUCCEEDED", False, 2)


def test_our_own_mark_in_the_text_finds_the_lost_note(h: Harness) -> None:
    copy = backup(h)
    h.run("t1")
    _edited(h)
    restore(h, copy)
    assert reported(h.run("t1", "ev2")) == ("SUCCEEDED", "note_99", True)
    assert h.adapter.post_calls == 1


@pytest.mark.parametrize("more", [(), ("saf-" + "d" * 24,)])
def test_an_unknown_mark_in_the_text_leaves_the_note_unclear(
    h: Harness, monkeypatch: pytest.MonkeyPatch, more: tuple[str, ...]
) -> None:
    """Of another version, or next to a copied one: a person decides, no note is lost silently."""
    copy = backup(h)
    h.run("t1")
    _edited(h, *more)
    restore(h, copy)
    if not more:
        new_version(monkeypatch)
    assert h.run("t1", "ev2").error_code == "OWN_NOTE_UNCLEAR" and h.adapter.post_calls == 1


def test_a_note_without_a_marker_does_not_hold_back_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = _own_note(1, -1, correlation_id=None)
    h = Harness(tmp_path, [ticket("t1", "Cannot connect", BODY, entries=[note])])
    monkeypatch.setattr("saf_core.fsm.runner.calculate_sla_and_rules", _defect)
    with pytest.raises(ZeroDivisionError):
        h.run("t1")
    assert h.adapter.post_calls == 1


def test_every_version_of_the_note_is_listed() -> None:
    """Whoever raises the version adds the old one to ``EARLIER_VERSIONS`` and here."""
    versions = (*ledger_write.EARLIER_VERSIONS, ledger_write.WORKFLOW_VERSION)
    assert versions == ("mode_a.internal_note.v1",)


def test_an_older_version_s_note_about_an_earlier_message_does_not_count(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = backup(h)
    h.run("t1")
    note = entries(h)[-1]
    later = entry("t1_e1", "client", "It also fails on another computer.", When(-1, "contact_a"))
    entries(h)[:] = [entries(h)[0], later, {**note, "created_at": REF}]
    restore(h, copy)
    monkeypatch.setattr(ledger_write, "EARLIER_VERSIONS", (ledger_write.WORKFLOW_VERSION,))
    new_version(monkeypatch)
    assert not h.run("t1", "ev2").already_existed and h.adapter.post_calls == 2


@pytest.mark.parametrize("restored", [False, True])
def test_the_note_of_another_tenant_does_not_count(h: Harness, restored: bool) -> None:
    """Two tenants, one database and the same ticket."""
    second = AUTH.model_copy(update={"tenant_id": "tenant_b"})
    _run_as(h, second, "ev0")
    if restored:
        copy = backup(h)
        entries(h).append(entry("t1_e1", "client", "It still fails.", When(-0.5, "contact_a")))
        _run_as(h, second, "ev1")  # the backup knows the tenant, not this note
        restore(h, copy)
    before = h.adapter.post_calls
    assert not h.run("t1", "ev2").already_existed and h.adapter.post_calls == before + 1


def _run_as(h: Harness, auth: AuthContext, event: str) -> None:
    mine, h.auth = h.auth, auth
    assert h.run("t1", event).outcome == "SUCCEEDED"
    h.auth = mine


def test_the_note_about_an_earlier_message_does_not_answer_the_newer_one(h: Harness) -> None:
    """The customer wrote while the program worked, so the note stands after both messages."""
    copy = backup(h)
    h.run("t1")
    note = entries(h)[-1]
    later = entry("t1_e1", "client", "It also fails on another computer.", When(-1, "contact_a"))
    entries(h)[:] = [entries(h)[0], later, {**note, "created_at": REF}]
    restore(h, copy)
    assert not h.run("t1", "ev2").already_existed and h.adapter.post_calls == 2


def test_the_warning_for_an_unreadable_ticket_is_not_the_answer(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    copy = backup(h)
    with monkeypatch.context() as broken:
        broken.setattr("saf_core.fsm.runner.calculate_sla_and_rules", _defect)
        with pytest.raises(ZeroDivisionError):
            h.run("t1")
    assert h.adapter.post_calls == 1
    restore(h, copy)
    assert not h.run("t1", "ev2").already_existed and h.adapter.post_calls == 2


def _defect(*_args: object) -> None:
    raise ZeroDivisionError


def test_a_message_from_after_the_restore_needs_no_search(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    new = {**ticket("t1", "Cannot connect", BODY)["entries"][0], "created_at": now}
    h = Harness(tmp_path, [{**ticket("t1", "Cannot connect", BODY), "entries": [new]}])
    h.runner.ledger.clock = lambda: now - timedelta(hours=2)
    h.runner.ledger.restore.restored_at()
    h.runner.ledger.clock = lambda: now
    reads = _count_reads(h)
    assert h.run("t1").outcome == "SUCCEEDED" and reads == ["t1"]


def _count_reads(h: Harness) -> list[str]:
    real, reads = h.adapter.get_ticket_bundle, []

    async def counted(ticket_id: str) -> CanonicalTicketBundle:
        reads.append(ticket_id)
        return await real(ticket_id)

    h.adapter.get_ticket_bundle = counted  # type: ignore[method-assign]
    return reads


@pytest.mark.parametrize(
    ("hidden", "written"),
    [
        ([], True),
        (["saf-" + "b" * 24], False),  # nobody can tell which message it answers
        (["saf-" + "b" * 32 + ".hitl.risk"], True),  # another kind of note
        (None, False),  # the adapter cannot list its notes
    ],
)
def test_a_ticket_that_was_not_read_completely(
    h: Harness, monkeypatch: pytest.MonkeyPatch, hidden: Sequence[str] | None, written: bool
) -> None:
    real = h.adapter.get_ticket_bundle

    async def cut(ticket_id: str) -> CanonicalTicketBundle:
        bundle = await real(ticket_id)
        return bundle.model_copy(update={"is_source_incomplete": True})

    async def markers(_ticket_id: str) -> list[str]:
        return list(hidden or ())

    monkeypatch.setattr(h.adapter, "get_ticket_bundle", cut)
    monkeypatch.setattr(h.adapter, "list_note_correlation_ids", markers)
    if hidden is None:
        monkeypatch.setattr("saf_core.gateway.gateway.NoteMarkerSource", type("Other", (), {}))
    out = h.run("t1")
    assert h.adapter.post_calls == int(written)
    assert out.error_code == (None if written else "OWN_NOTE_NOT_CHECKED")


def test_a_note_that_the_size_limit_left_out_is_found(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    entries(h)[0]["body"] = f"{BODY} " + "long text " * 2000
    copy = backup(h)
    h.run("t1")
    assert not [
        e for e in run_sync(h.adapter.get_ticket_bundle("t1")).entries if e.kind != "client"
    ]
    restore(h, copy)
    new_version(monkeypatch)
    assert h.run("t1", "ev2").already_existed and h.adapter.post_calls == 1
