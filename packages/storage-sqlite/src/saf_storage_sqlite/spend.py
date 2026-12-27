"""Money reserved and used for paid model calls, for each tenant and UTC day (G-06).

Whole millionths of one currency, never ``float``. ``reserve_spend`` reads the sums and writes the
reservation in one ``BEGIN IMMEDIATE`` transaction, so parallel callers and processes cannot take
the same rest. A reservation counts in full until ``settle_spend`` replaces it by the real amount; a
process that dies in between frees nothing.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from .errors import StorageError

_NOW = Callable[[], datetime]
_SUMS = """
SELECT COALESCE(SUM(used_micros) FILTER (WHERE tenant_id = :tenant), 0) AS used,
       COALESCE(SUM(reserved_micros)
                FILTER (WHERE tenant_id = :tenant AND used_micros IS NULL), 0) AS reserved,
       COALESCE(SUM(COALESCE(used_micros, reserved_micros)), 0) AS all_tenants,
       COUNT(*) FILTER (WHERE currency != :currency) AS foreign_rows
FROM model_spend WHERE day = :day
"""


class SpendCurrencyError(StorageError):
    """The day already has amounts in another currency; they cannot be added up."""


@dataclass(frozen=True)
class SpendLimit:
    """Upper limits of one day, in millionths of ``currency``."""

    currency: str
    tenant_micros: int
    all_tenants_micros: int


@dataclass(frozen=True)
class SpendCall:
    tenant_id: str
    provider: str
    model_id: str
    micros: int  # the worst case of this one attempt


@dataclass(frozen=True)
class DaySpend:
    """What counts against the limits of ``day``."""

    day: str
    used_micros: int  # settled, this tenant
    reserved_micros: int  # not settled, this tenant
    all_tenants_micros: int  # both, every tenant

    @property
    def tenant_micros(self) -> int:
        return self.used_micros + self.reserved_micros


def _spend_day(conn: sqlite3.Connection, now: datetime) -> str:
    """The UTC day of ``now``, but never earlier than the latest day in the table: a clock that is
    moved back stays in the day it came from and gets no second budget."""
    if now.tzinfo is None:
        raise ValueError("the time of a reservation needs a timezone")
    latest: str | None = conn.execute("SELECT MAX(day) FROM model_spend").fetchone()[0]
    return max(now.astimezone(UTC).date().isoformat(), latest or "")


def day_spend(
    conn: sqlite3.Connection, tenant_id: str, currency: str, now: _NOW = lambda: datetime.now(UTC)
) -> DaySpend:
    """The sums of the current day. Reads only."""
    day = _spend_day(conn, now())
    params = {"tenant": tenant_id, "currency": currency, "day": day}
    row = conn.execute(_SUMS, params).fetchone()
    if row["foreign_rows"]:
        raise SpendCurrencyError(f"{day} has amounts in another currency than {currency}")
    return DaySpend(day, int(row["used"]), int(row["reserved"]), int(row["all_tenants"]))


def reserve_spend(
    conn: sqlite3.Connection,
    call: SpendCall,
    limit: SpendLimit,
    now: _NOW = lambda: datetime.now(UTC),
) -> tuple[int | None, DaySpend]:
    """Reserve ``call.micros`` if it still fits both limits. Returns the id of the reservation, or
    ``None`` when it does not fit, and the sums before it."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        before = day_spend(conn, call.tenant_id, limit.currency, now)
        fits = (
            before.tenant_micros + call.micros <= limit.tenant_micros
            and before.all_tenants_micros + call.micros <= limit.all_tenants_micros
        )
        row_id = _insert(conn, call, limit.currency, before.day) if fits else None
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    return row_id, before


def _insert(conn: sqlite3.Connection, call: SpendCall, currency: str, day: str) -> int:
    row = conn.execute(
        "INSERT INTO model_spend (tenant_id, day, provider, model_id, currency, reserved_micros, "
        "reserved_at) VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
        (
            call.tenant_id,
            day,
            call.provider,
            call.model_id,
            currency,
            call.micros,
            datetime.now(UTC).isoformat(),
        ),
    ).fetchone()
    return int(row[0])


def settle_spend(conn: sqlite3.Connection, reservation_id: int, used_micros: int) -> None:
    """Replace an open reservation by the real amount, which may also be higher. The day of the
    reservation stays. A second settlement is refused by the table."""
    changed = conn.execute(
        "UPDATE model_spend SET used_micros = ?, settled_at = ? WHERE id = ?",
        (used_micros, datetime.now(UTC).isoformat(), reservation_id),
    ).rowcount
    if changed != 1:
        raise StorageError("the reservation does not exist")
