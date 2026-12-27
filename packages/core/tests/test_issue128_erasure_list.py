"""G-09 safe restore: erasures are listed outside the database, and repeated from there."""

from __future__ import annotations

import json
import multiprocessing
import os
import sqlite3
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from saf_core.memory import MemoryManager, NewSummary, TaintedText, TrustLevel
from saf_core.memory.cli import main
from saf_core.memory.erasure_list import ErasureList, is_opaque
from t15_testkit import EMAIL, Clock, T, count, make_db

LIST = "saf_erasures.jsonl"


@pytest.fixture
def safe(tmp_path: Path) -> Path:
    """The folder of the second copy."""
    folder = tmp_path / "other-disk"
    folder.mkdir()
    return folder


def remember(tmp_path: Path, *subjects: str) -> None:
    text = TaintedText("case", TrustLevel.UNTRUSTED_EXTERNAL)
    memory = MemoryManager(make_db(tmp_path), clock=Clock())
    for subject in subjects:
        memory.write_case_summary(T, NewSummary(subject, f"sum-{subject}", text))


def erase(tmp_path: Path, *extra: str, subject: str = "subj_A") -> int:
    where = ["--tenant", T, "--db", str(tmp_path / "memory.db")]
    return main(["gdpr", "delete-subject", *where, "--subject", subject, *extra])


def repeat(tmp_path: Path, *extra: str) -> int:
    where = ["--tenant", T, "--db", str(tmp_path / "memory.db")]
    since = [] if {"--since", "--all"} & set(extra) else ["--all"]
    return main(["gdpr", "repeat-erasures", *where, *since, *extra])


def lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def left(tmp_path: Path) -> int:
    return count(make_db(tmp_path), "case_summaries")


def test_an_erasure_is_listed_twice_with_id_and_date_only(tmp_path: Path, safe: Path) -> None:
    remember(tmp_path, "subj_A")
    assert erase(tmp_path) == 0 and not (tmp_path / LIST).exists()  # only counted
    assert erase(tmp_path, "--confirm", "--erasure-copy", str(safe / LIST)) == 0
    assert left(tmp_path) == 0
    (entry,) = lines(tmp_path / LIST)
    assert lines(safe / LIST) == [entry]
    assert entry.keys() == {"at", "subject", "tenant"}
    assert (entry["subject"], entry["tenant"]) == ("subj_A", T)


@pytest.mark.parametrize("copy", [None, "memory-folder", "missing-folder"])
def test_without_a_second_copy_elsewhere_nothing_is_erased(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], copy: str | None
) -> None:
    remember(tmp_path, "subj_A")
    places = {"memory-folder": tmp_path / "copy.jsonl", "missing-folder": tmp_path / "no" / LIST}
    extra = [] if copy is None else ["--erasure-copy", str(places[copy])]
    assert erase(tmp_path, "--confirm", *extra) == 2
    assert "--erasure-copy" in capsys.readouterr().err
    assert left(tmp_path) == 1 and not (tmp_path / LIST).exists()


@pytest.mark.parametrize("broken", ["first", "copy"])
def test_an_erasure_that_cannot_be_listed_does_not_happen(
    tmp_path: Path, safe: Path, capsys: pytest.CaptureFixture[str], broken: str
) -> None:
    remember(tmp_path, "subj_A")
    ((tmp_path if broken == "first" else safe) / LIST).mkdir()  # cannot be opened as a file
    assert erase(tmp_path, "--confirm", "--erasure-copy", str(safe / LIST)) == 1
    assert "nothing was erased" in capsys.readouterr().err
    assert left(tmp_path) == 1


def test_the_list_is_written_before_the_rows_go(
    tmp_path: Path, safe: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remember(tmp_path, "subj_A")

    def stop(*_args: object, **_more: object) -> None:
        assert lines(tmp_path / LIST) == lines(safe / LIST) != []
        raise KeyboardInterrupt

    monkeypatch.setattr(MemoryManager, "delete_subject", stop)
    with pytest.raises(KeyboardInterrupt):
        erase(tmp_path, "--confirm", "--erasure-copy", str(safe / LIST))
    assert left(tmp_path) == 1


def test_listed_erasures_are_repeated_and_nobody_else(
    tmp_path: Path, safe: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_db(tmp_path)
    copy = ("--erasure-copy", str(safe / LIST))
    for subject in ("subj_A", "subj_B"):
        assert erase(tmp_path, "--confirm", *copy, subject=subject) == 0
    ErasureList((tmp_path / LIST, safe / LIST)).record("another_tenant", "subj_C", Clock()())
    remember(tmp_path, "subj_A", "subj_B", "subj_C")  # as a restored backup would
    capsys.readouterr()
    assert repeat(tmp_path, *copy) == 0
    counted = json.loads(capsys.readouterr().out)
    assert (counted["dry_run"], counted["erasures"], counted["found_again"]) == (True, 2, 2)
    assert left(tmp_path) == 3
    assert repeat(tmp_path, *copy, "--confirm") == 0
    out = capsys.readouterr().out
    assert json.loads(out)["found_again"] == 2 and "subj_" not in out
    assert left(tmp_path) == 1 and count(make_db(tmp_path), "case_summaries", "subj_C") == 1
    assert len(lines(tmp_path / LIST)) == 3  # a repeat is no new erasure


@pytest.mark.parametrize("lost", ["first", "copy"])
def test_one_of_the_two_lists_is_enough_and_the_loss_is_named(
    tmp_path: Path, safe: Path, capsys: pytest.CaptureFixture[str], lost: str
) -> None:
    make_db(tmp_path)
    copy = ("--erasure-copy", str(safe / LIST))
    assert erase(tmp_path, "--confirm", *copy) == 0
    ((tmp_path if lost == "first" else safe) / LIST).unlink()
    remember(tmp_path, "subj_A")
    capsys.readouterr()
    assert repeat(tmp_path, *copy, "--confirm") == 1  # done, but somebody must look
    assert json.loads(capsys.readouterr().out)["problems"] == ["one_list_missing"]
    assert left(tmp_path) == 0


def test_no_list_at_all_is_not_taken_for_no_erasures(tmp_path: Path, safe: Path) -> None:
    make_db(tmp_path)
    assert repeat(tmp_path, "--erasure-copy", str(safe / LIST), "--confirm") == 2


def test_a_damaged_line_is_reported_and_the_others_are_repeated(
    tmp_path: Path, safe: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_db(tmp_path)
    copy = ("--erasure-copy", str(safe / LIST))
    with (tmp_path / LIST).open("w", encoding="utf-8") as torn:
        torn.write('{"at": "2026-')  # the computer stopped while it wrote
    assert erase(tmp_path, "--confirm", *copy) == 0
    remember(tmp_path, "subj_A")
    capsys.readouterr()
    assert repeat(tmp_path, *copy, "--confirm") == 1
    assert json.loads(capsys.readouterr().out)["problems"] == ["damaged_lines"]
    assert left(tmp_path) == 0


def test_a_reference_that_is_no_opaque_id_is_erased_but_not_listed(
    tmp_path: Path, safe: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    remember(tmp_path, EMAIL)
    copy = ("--erasure-copy", str(safe / LIST))
    assert erase(tmp_path, "--confirm", *copy, subject=EMAIL) == 0
    assert "erasure_not_repeatable" in capsys.readouterr().out
    assert left(tmp_path) == 0
    assert EMAIL not in (tmp_path / LIST).read_text() + (safe / LIST).read_text()
    assert repeat(tmp_path, *copy) == 1
    assert json.loads(capsys.readouterr().out)["problems"] == ["repeat_by_hand"]


@pytest.mark.parametrize("which", [[], ["--since", "2026-01-01"], ["--since", "now", "--all"]])
def test_a_repeat_needs_a_start_or_an_explicit_all(
    tmp_path: Path, safe: Path, capsys: pytest.CaptureFixture[str], which: list[str]
) -> None:
    """Data stored lawfully after an earlier erasure must not go by accident."""
    make_db(tmp_path)
    copy = ["--erasure-copy", str(safe / LIST)]
    assert erase(tmp_path, "--confirm", *copy) == 0
    remember(tmp_path, "subj_A")
    where = ["--tenant", T, "--db", str(tmp_path / "memory.db")]
    assert main(["gdpr", "repeat-erasures", *where, *copy, *which, "--confirm"]) == 2
    assert "--since" in capsys.readouterr().err and left(tmp_path) == 1


def test_only_erasures_since_the_backup_are_repeated(
    tmp_path: Path, safe: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clock, listed = Clock(), ErasureList((tmp_path / LIST, safe / LIST))
    start = clock()
    listed.record(T, "subj_A", start - timedelta(seconds=1))  # came back since: a new consent
    listed.record(T, EMAIL, start - timedelta(seconds=1))
    listed.record(T, "subj_B", start)
    remember(tmp_path, "subj_A", "subj_B")
    copy = ("--erasure-copy", str(safe / LIST), "--since", start.isoformat())
    assert repeat(tmp_path, *copy, "--confirm") == 0
    assert json.loads(capsys.readouterr().out)["erasures"] == 1
    assert count(make_db(tmp_path), "case_summaries", "subj_A") == 1 and left(tmp_path) == 1


def test_an_entry_without_a_readable_time_is_reported(tmp_path: Path) -> None:
    entry = {"tenant": T, "subject": "subj_A", "at": "yesterday"}
    (tmp_path / LIST).write_text(json.dumps(entry) + "\n", encoding="utf-8")
    listed = ErasureList((tmp_path / LIST,)).read(T, None)
    assert (listed.subjects, listed.problems) == ((), ("damaged_lines",))


@pytest.mark.parametrize("error", [sqlite3.OperationalError("locked"), OSError("disk")])
def test_a_failure_in_the_middle_of_a_repeat_counts_who_is_done(
    tmp_path: Path,
    safe: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
) -> None:
    listed = ErasureList((tmp_path / LIST, safe / LIST))
    for subject in ("subj_A", "subj_B", "subj_C"):
        listed.record(T, subject, Clock()())
    remember(tmp_path, "subj_A", "subj_B", "subj_C")
    real = MemoryManager.delete_subject

    def fails_for_b(self: MemoryManager, tenant: str, subject: str, **more: Any) -> Any:
        if subject == "subj_B":
            raise error
        return real(self, tenant, subject, **more)

    monkeypatch.setattr(MemoryManager, "delete_subject", fails_for_b)
    copy = ("--erasure-copy", str(safe / LIST))
    assert repeat(tmp_path, *copy, "--confirm") == 1
    out = json.loads(capsys.readouterr().out)
    assert (out["ok"], out["erasures"], out["done"], out["not_done"]) == (False, 3, 2, 1)
    assert out["errors"] == [f"failed:{type(error).__name__}"]
    assert left(tmp_path) == 1
    monkeypatch.undo()
    assert repeat(tmp_path, *copy, "--confirm") == 0 and left(tmp_path) == 0


@pytest.mark.parametrize(
    ("subject", "listed"),
    [
        ("+491701234567", False),
        ("00491701234567", False),
        ("(030)1234-567", False),
        ("030/123.45.67", False),
        ("user:+491701234567", False),
        ("12345678901", True),  # an id of a helpdesk: digits only
        ("user:7", True),
        ("0b9f6f0e-1111-4222-8333-444455556666", True),
    ],
)
def test_what_looks_like_a_phone_number_is_not_listed(subject: str, listed: bool) -> None:
    assert is_opaque(subject) is listed


def _add_many(files: tuple[Path, ...], writer: int) -> None:
    listed = ErasureList(files)
    for n in range(40):
        listed.record(T, f"p{writer}_{n}", Clock()())


def test_erasures_at_the_same_time_are_all_listed(tmp_path: Path) -> None:
    files = (tmp_path / "a", tmp_path / "b")
    context = multiprocessing.get_context("spawn")
    writers = [context.Process(target=_add_many, args=(files, n)) for n in range(3)]
    for writer in writers:
        writer.start()
    for writer in writers:
        writer.join()
    listed = ErasureList(files).read(T, None)
    assert (len(listed.subjects), listed.problems) == (120, ())
    assert [len(lines(file)) for file in files] == [120, 120]


def test_two_names_of_one_file_are_no_two_copies(tmp_path: Path, safe: Path) -> None:
    remember(tmp_path, "subj_A")
    (tmp_path / LIST).touch()
    (safe / LIST).hardlink_to(tmp_path / LIST)
    assert erase(tmp_path, "--confirm", "--erasure-copy", str(safe / LIST)) == 2
    assert left(tmp_path) == 1


def test_only_the_owner_can_read_a_new_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []
    real = os.open

    def opened(path: Path, flags: int, mode: int = 0o777) -> int:
        asked.append(mode)
        return real(path, flags, mode)

    monkeypatch.setattr(os, "open", opened)
    ErasureList((tmp_path / LIST,)).record(T, "subj_A", Clock()())
    assert asked == [0o600]
