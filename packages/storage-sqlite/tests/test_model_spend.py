"""G-06 (issue #125): the money of a day is reserved before a call and can never be taken twice."""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from saf_storage_sqlite import (
    Database,
    DaySpend,
    SpendCall,
    SpendCurrencyError,
    SpendLimit,
    StorageError,
    day_spend,
    init_db,
    reserve_spend,
    settle_spend,
)

NOON = datetime(2026, 6, 1, 12, tzinfo=UTC)
LIMIT = SpendLimit("EUR", 1000, 1000)


def at(moment: datetime) -> Callable[[], datetime]:
    return lambda: moment


def call(micros: int, tenant: str = "t") -> SpendCall:
    return SpendCall(tenant, "p", "m", micros)


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return init_db(tmp_path / "saf.db", fs_type_detector=lambda _p: "ext4")


@pytest.fixture
def conn(db: Database) -> sqlite3.Connection:
    return db.connect("ledger")


def test_exactly_the_limit_fits_and_one_more_does_not(conn: sqlite3.Connection) -> None:
    first, before = reserve_spend(conn, call(1000), LIMIT, at(NOON))
    assert first is not None and before == DaySpend("2026-06-01", 0, 0, 0)
    refused, before = reserve_spend(conn, call(1), LIMIT, at(NOON))
    assert refused is None and before.reserved_micros == 1000


def test_the_real_amount_replaces_the_reservation_once(conn: sqlite3.Connection) -> None:
    row, _ = reserve_spend(conn, call(1000), LIMIT, at(NOON))
    assert row is not None
    settle_spend(conn, row, 300)
    assert day_spend(conn, "t", "EUR", at(NOON)) == DaySpend("2026-06-01", 300, 0, 300)
    with pytest.raises(sqlite3.IntegrityError, match="settled once"):
        settle_spend(conn, row, 1)
    with pytest.raises(StorageError):
        settle_spend(conn, row + 1, 1)


def test_a_real_amount_above_the_reservation_counts_in_full(conn: sqlite3.Connection) -> None:
    row, _ = reserve_spend(conn, call(10), LIMIT, at(NOON))
    assert row is not None
    settle_spend(conn, row, 5000)
    assert reserve_spend(conn, call(1), LIMIT, at(NOON))[0] is None


def test_rows_cannot_be_deleted_or_made_smaller(conn: sqlite3.Connection) -> None:
    reserve_spend(conn, call(10), LIMIT, at(NOON))
    for sql in ("DELETE FROM model_spend", "UPDATE model_spend SET reserved_micros = 1"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)


@pytest.mark.parametrize("micros", [0, -5, 0.5])
def test_an_amount_that_is_no_positive_whole_number_is_refused(
    conn: sqlite3.Connection, micros: int
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        reserve_spend(conn, call(micros), LIMIT, at(NOON))
    assert not conn.in_transaction


def test_each_tenant_has_a_limit_and_all_together_too(conn: sqlite3.Connection) -> None:
    limit = SpendLimit("EUR", 1000, 1500)
    assert reserve_spend(conn, call(1000, "a"), limit, at(NOON))[0] is not None
    assert reserve_spend(conn, call(501, "b"), limit, at(NOON))[0] is None
    assert reserve_spend(conn, call(500, "b"), limit, at(NOON))[0] is not None
    assert day_spend(conn, "b", "EUR", at(NOON)) == DaySpend("2026-06-01", 0, 500, 1500)


def test_the_day_changes_at_midnight_utc(conn: sqlite3.Connection) -> None:
    late = datetime(2026, 6, 2, 1, 59, tzinfo=timezone(timedelta(hours=2)))  # 23:59 UTC
    row, before = reserve_spend(conn, call(1000), LIMIT, at(late))
    assert before.day == "2026-06-01" and row is not None
    second, before = reserve_spend(conn, call(1000), LIMIT, at(late + timedelta(minutes=1)))
    assert before.day == "2026-06-02" and second is not None
    settle_spend(conn, row, 1)  # belongs to the day before
    assert reserve_spend(conn, call(1), LIMIT, at(late + timedelta(minutes=2)))[0] is None


def test_a_clock_moved_back_gives_no_second_budget(conn: sqlite3.Connection) -> None:
    reserve_spend(conn, call(1000), LIMIT, at(NOON))
    for back in (timedelta(hours=1), timedelta(days=1), timedelta(days=400)):
        row, before = reserve_spend(conn, call(1), LIMIT, at(NOON - back))
        assert row is None and before.day == "2026-06-01"
    assert reserve_spend(conn, call(1, "other"), LIMIT, at(NOON - timedelta(days=1)))[0] is None


def test_another_currency_on_the_same_day_is_refused(conn: sqlite3.Connection) -> None:
    reserve_spend(conn, call(1), LIMIT, at(NOON))
    with pytest.raises(SpendCurrencyError):
        reserve_spend(conn, call(1), SpendLimit("USD", 1000, 1000), at(NOON))
    assert not conn.in_transaction


def test_threads_cannot_take_the_same_rest(db: Database) -> None:
    taken: list[int] = []
    start = threading.Barrier(8)

    def run() -> None:
        conn = db.connect("ledger")
        start.wait()
        for _ in range(20):
            row, _ = reserve_spend(conn, call(30), LIMIT, at(NOON))
            if row is not None:
                taken.append(row)
        conn.close()

    threads = [threading.Thread(target=run) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(taken) == 33  # 33 * 30 = 990 of 1000, out of 160 attempts
    assert day_spend(db.connect(), "t", "EUR", at(NOON)).tenant_micros == 990


WORKER = """
import sys
from datetime import UTC, datetime
from saf_storage_sqlite import Database, SpendCall, SpendLimit, reserve_spend
conn = Database(sys.argv[1]).connect("ledger")
print("ready", flush=True)
sys.stdin.readline()
now = lambda: datetime(2026, 6, 1, 12, tzinfo=UTC)
call, limit = SpendCall("t", "p", "m", 30), SpendLimit("EUR", 1000, 1000)
print(sum(reserve_spend(conn, call, limit, now)[0] is not None for _ in range(40)))
"""


def test_processes_cannot_take_the_same_rest(db: Database) -> None:
    command = [sys.executable, "-c", WORKER, str(db.path)]
    workers = [
        subprocess.Popen(  # noqa: S603
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
        )
        for _ in range(3)
    ]
    for worker in workers:
        assert worker.stdout is not None and worker.stdout.readline().strip() == "ready"
    for worker in workers:
        assert worker.stdin is not None
        worker.stdin.write("go\n")
        worker.stdin.flush()
    taken = [int(worker.communicate(timeout=60)[0]) for worker in workers]
    assert sum(taken) == 33
    assert day_spend(db.connect(), "t", "EUR", at(NOON)).tenant_micros == 990
