"""G-09 safe restore: how the program knows that its database is an older copy."""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest
from saf_core.reliability import LedgerError, restore
from saf_core.reliability.restore import MARGIN, RestoreState
from saf_storage_sqlite import Database
from t12_testkit import T0, Remote, Rig, rig, run, step


@pytest.fixture
def bench(tmp_path: Path) -> Rig:
    return rig(tmp_path)


def write(bench: Rig, name: str) -> Remote:
    remote = Remote()
    run(bench.ledger.execute(step(remote, idem=name), reconcile_window_sec=60))
    return remote


def backup(bench: Rig) -> Path:
    copy = bench.db.path.with_name("backup.db")
    with closing(bench.db.connect()) as source, closing(sqlite3.connect(copy)) as target:
        source.backup(target)
    return copy


def put_back(bench: Rig, copy: Path) -> None:
    for name in ("", "-wal", "-shm"):
        bench.db.path.with_name(bench.db.path.name + name).unlink(missing_ok=True)
    shutil.copy(copy, bench.db.path)


def mark(bench: Rig) -> Path:
    return bench.db.path.with_name(bench.db.path.name + ".last-write")


def test_a_first_start_is_treated_like_a_restore_once(bench: Rig) -> None:
    """Nobody can tell a new installation from one that lost its database."""
    assert bench.ledger.restore.restored_at() == T0
    bench.clock.advance(3600)
    write(bench, "one")
    assert bench.ledger.restore.restored_at() == T0  # later writes and starts do not move it
    assert rig(bench.db.path.parent).ledger.restore.restored_at() == T0


def test_an_older_copy_is_noticed_although_the_program_wrote_again(bench: Rig) -> None:
    write(bench, "one")
    copy = backup(bench)
    write(bench, "two")
    put_back(bench, copy)
    bench.clock.advance(7200)
    write(bench, "three")  # the write itself looks first
    assert bench.ledger.restore.restored_at() == T0 + timedelta(seconds=7200)


def test_a_repeated_step_counts_as_a_write(bench: Rig) -> None:
    """It gets no new row in the ledger, so a comparison of the rows would miss it."""
    write(bench, "one")
    conn = bench.db.connect()
    conn.execute("UPDATE execution_ledger SET status = 'FAILED'")
    conn.close()
    copy = backup(bench)
    write(bench, "one")
    put_back(bench, copy)
    bench.clock.advance(60)
    assert bench.ledger.restore.restored_at() == T0 + timedelta(seconds=60)


def test_a_copy_with_every_write_is_no_older_copy(bench: Rig) -> None:
    write(bench, "one")
    put_back(bench, backup(bench))
    bench.clock.advance(60)
    assert bench.ledger.restore.restored_at() == T0


def _delete(path: Path) -> None:
    path.unlink()


def _damage(path: Path) -> None:
    path.write_bytes(b"\xff\x00")


@pytest.mark.parametrize("change", [_delete, _damage])
def test_without_a_readable_mark_a_restore_is_assumed(
    bench: Rig, change: Callable[[Path], None]
) -> None:
    write(bench, "one")
    change(mark(bench))
    bench.clock.advance(60)
    assert bench.ledger.restore.restored_at() == T0 + timedelta(seconds=60)


def test_what_cannot_be_marked_is_not_sent(bench: Rig) -> None:
    mark(bench).mkdir()
    remote = Remote()
    with pytest.raises(LedgerError) as refused:
        run(bench.ledger.execute(step(remote, idem="one"), reconcile_window_sec=60))
    assert refused.value.code == "LAST_WRITE_NOT_RECORDED"
    assert remote.posts == 0 and bench.status(idem="one") == "FAILED"  # may be tried again


class Locked:
    """Another program holds the file for a moment, as a virus scanner on Windows does."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, times: int) -> None:
        self.left, self.real = times, os.open
        monkeypatch.setattr(os, "open", self)
        monkeypatch.setattr(restore, "sleep", lambda _seconds: None)

    def __call__(self, path: Path, flags: int, mode: int = 0o777) -> int:
        if str(path).endswith(restore.SUFFIX) and self.left:
            self.left -= 1
            raise PermissionError(13, "in use")
        return self.real(path, flags, mode)


@pytest.mark.parametrize("times", [1, 3])
def test_a_short_lock_on_the_file_is_waited_for(
    bench: Rig, monkeypatch: pytest.MonkeyPatch, times: int
) -> None:
    write(bench, "one")
    bench.clock.advance(60)
    Locked(monkeypatch, times)
    assert bench.ledger.restore.restored_at() == T0  # no false alarm
    Locked(monkeypatch, times)
    assert write(bench, "two").posts == 1


def test_a_long_lock_ends_in_one_clear_error(bench: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    write(bench, "one")
    Locked(monkeypatch, 1000)
    with pytest.raises(LedgerError) as refused:
        bench.ledger.may_have_forgotten(T0)
    assert refused.value.code == "LAST_WRITE_NOT_RECORDED"


def test_the_file_is_next_to_the_real_database(bench: Rig, tmp_path: Path) -> None:
    """With two marks for one database, each name would take the other for a restore."""
    write(bench, "one")
    link = tmp_path / "link.db"
    try:
        link.symlink_to(bench.db.path)
    except OSError:
        pytest.skip("this account may not make links")
    assert RestoreState(Database(link), bench.clock).file == bench.ledger.restore.file


def test_only_messages_from_before_the_restore_need_the_search(bench: Rig) -> None:
    ledger = bench.ledger
    assert ledger.may_have_forgotten(T0 - timedelta(days=30))
    assert ledger.may_have_forgotten(T0 + MARGIN)  # clocks differ
    assert not ledger.may_have_forgotten(T0 + MARGIN + timedelta(seconds=1))
