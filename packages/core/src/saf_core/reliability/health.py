"""``saf-cli health --tenant <id> --db <path>``: is the agent getting worse? (G-07)

Six numbers of one tenant as JSON; IDs and texts are never shown. The database is opened read-only.
Exit 0: nothing found, 1: ``problems`` names what a person must look at, 2: it cannot be checked
(usage error, no database, a tenant without any run, write or audit record).

- ``schema_version`` is the one of the database: an older one is upgraded at the next start of the
  program, and one of a newer program cannot be checked.
- A dead-lettered event and a write with an unclear outcome are a problem at once.
- So is a search without a single readable article: the import is broken, whatever was asked.
- Shares are numbers only until ``MIN_RUNS`` runs: one empty search of two says nothing.
- Nobody knows whether a run without an end has stopped or still works (there is no heartbeat). It
  is a problem after ``OPEN_RUN_GRACE``, and no longer after ``WINDOW``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath

from saf_storage_sqlite.engine import SCHEMA_VERSION

MIN_RUNS = 20
WINDOW = timedelta(days=7)
#: A run needs minutes, never an hour. Without this, every check during normal work would fail.
OPEN_RUN_GRACE = timedelta(hours=1)
MAX_EMPTY_PERCENT = 50
UNKNOWN = "stopped or still working: unknown"
NOT_MEASURED = (
    "The searches and hand-overs of the chat are not measured. Its writes and open runs are.",
    "Failed runs: see the runbook, section 6. Ticket changes: saf-cli change list.",
    "The cost is an estimate for ended runs. Failed calls are only in saf-cli spend today.",
    "Of the local models, only those of Ollama are known to cost nothing; others need a price.",
)

#: Only an automatic run has ``llm_calls`` in its record; ``kb_found`` is missing in older ones.
#: A suppressed echo or an event that was set aside before did no work, so it is no run here.
_RUNS = """
SELECT COUNT(*) AS runs, COUNT(readable) AS searched,
       COUNT(*) FILTER (WHERE found = 0) AS empty,
       COUNT(*) FILTER (WHERE action = 'HITL_PAUSE' OR review IS NOT NULL) AS person,
       (SELECT readable FROM runs WHERE readable IS NOT NULL ORDER BY seq DESC LIMIT 1) AS readable
FROM runs WHERE action IS NOT NULL OR outcome NOT IN ('SKIPPED', 'SUCCEEDED')
"""
_AUTOMATIC = """
WITH runs AS (
    SELECT seq, json_extract(decision_json, '$.kb_found') AS found,
           json_extract(decision_json, '$.kb_readable') AS readable,
           json_extract(decision_json, '$.action') AS action,
           json_extract(decision_json, '$.outcome') AS outcome,
           json_extract(decision_json, '$.human_review_reason') AS review
    FROM audit_trail_decisions
    WHERE tenant_id = :tenant AND created_at >= :since
      AND json_type(decision_json, '$.llm_calls') IS NOT NULL
)
"""
_DEAD = """
SELECT COUNT(*) AS count, MIN(started_at) AS oldest FROM workflow_runs
WHERE tenant_id = :tenant AND fsm_state = 'DEAD_LETTER'
"""
#: A PENDING step with a lease is being written at this moment.
_UNCLEAR = """
SELECT COUNT(*) AS count, MIN(updated_at) AS oldest FROM execution_ledger
WHERE tenant_id = :tenant AND (status IN ('RECONCILING', 'AMBIGUOUS', 'PARTIAL_FAILURE')
      OR (status = 'PENDING' AND (lease_expires_at IS NULL OR lease_expires_at < :now)))
"""
_OPEN = """
SELECT COUNT(*) FILTER (WHERE started_at >= :since) AS count,
       MIN(started_at) FILTER (WHERE started_at >= :since) AS oldest,
       COUNT(*) FILTER (WHERE started_at < :since) AS older
FROM workflow_runs WHERE tenant_id = :tenant AND finished_at IS NULL
"""
_COST = """
SELECT COALESCE(currency, 'unknown') AS currency, SUM(estimated_cost_usd) AS amount
FROM workflow_runs
WHERE tenant_id = :tenant AND started_at >= :today AND estimated_cost_usd IS NOT NULL
GROUP BY 1 ORDER BY 1
"""
#: Older records do not list their calls. Ollama runs only on local hosts and costs nothing, except
#: for the models that it passes on to its cloud (``is_cloud_model``).
_NO_PRICE = """
SELECT COUNT(*) FROM audit_trail_decisions a JOIN workflow_runs r ON r.run_id = a.run_id
WHERE a.tenant_id = :tenant AND r.started_at >= :today
  AND json_extract(a.decision_json, '$.llm_calls') > 0
  AND CASE WHEN json_type(a.decision_json, '$.run_details.model_calls') = 'array' THEN EXISTS (
      SELECT 1 FROM json_each(a.decision_json, '$.run_details.model_calls') AS call
      WHERE json_extract(call.value, '$.pricing_version') IS NULL
        AND (json_extract(call.value, '$.provider') IS NOT 'ollama'
             OR json_extract(call.value, '$.model') LIKE '%:cloud'
             OR json_extract(call.value, '$.model') LIKE '%-cloud'))
      ELSE r.estimated_cost_usd IS NULL END
"""
#: The chat has no runs, only audit records and the steps of its writes.
_KNOWN = """
SELECT EXISTS (SELECT 1 FROM workflow_runs WHERE tenant_id = :tenant)
    OR EXISTS (SELECT 1 FROM execution_ledger WHERE tenant_id = :tenant)
    OR EXISTS (SELECT 1 FROM audit_trail_decisions WHERE tenant_id = :tenant)
"""


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class Health:
    numbers: dict[str, object] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def add(self, name: str, number: object, problem: bool) -> None:
        self.numbers[name] = number
        if problem:
            self.problems.append(name)

    def as_dict(self) -> dict[str, object]:
        checked = {"ok": not self.problems, "problems": self.problems}
        return {**checked, **self.numbers, "not_measured": list(NOT_MEASURED)}


@dataclass(frozen=True)
class _Database:
    """Reads for one tenant at one time."""

    conn: sqlite3.Connection
    tenant: str
    now: datetime

    def row(self, sql: str) -> sqlite3.Row:
        found: sqlite3.Row = self.rows(sql)[0]
        return found

    def rows(self, sql: str) -> list[sqlite3.Row]:
        midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        times = {"now": self.now, "since": self.now - WINDOW, "today": midnight}
        params = {name: value.isoformat() for name, value in times.items()}
        return self.conn.execute(sql, {"tenant": self.tenant, **params}).fetchall()

    def minutes_since(self, started: str | None) -> int | None:
        if started is None:
            return None
        return max(0, int((self.now - datetime.fromisoformat(started)).total_seconds() // 60))


def _share(count: int, runs: int) -> dict[str, object]:
    """The share of a few runs would look like a trend and be none."""
    percent = round(100 * count / runs, 1) if runs >= MIN_RUNS else None
    return {"count": count, "of_runs": runs, "percent": percent}


def _count_automatic_runs(db: _Database, health: Health) -> None:
    row = db.row(_AUTOMATIC + _RUNS)
    empty = _share(row["empty"], row["searched"])
    too_many = row["searched"] >= MIN_RUNS and row["empty"] * 100 > (
        MAX_EMPTY_PERCENT * row["searched"]
    )
    newest = {"articles_readable_in_newest_search": row["readable"]}
    health.add("empty_searches", {**empty, **newest}, too_many or row["readable"] == 0)
    # How many tickets need a person depends on the policy, so there is no limit for it.
    health.add("given_to_a_person", _share(row["person"], row["runs"]), False)


def _count_open_runs(db: _Database, health: Health) -> None:
    row = db.row(_OPEN)
    age = db.minutes_since(row["oldest"])
    number = {
        "count": row["count"],
        "state": UNKNOWN if row["count"] else None,
        "oldest_age_min": age,
        "older_than_window": row["older"],
    }
    is_late = age is not None and age >= OPEN_RUN_GRACE.total_seconds() / 60
    health.add("runs_without_an_end", number, is_late)


def check_health(conn: sqlite3.Connection, tenant_id: str, now: datetime) -> Health | None:
    """``None``: nothing is stored for the tenant. A wrong tenant id must not look healthy."""
    db = _Database(conn, tenant_id, now.astimezone(UTC))
    if not db.row(_KNOWN)[0]:
        return None
    health = Health()
    _count_automatic_runs(db, health)
    for name, sql in (("set_aside", _DEAD), ("unclear_writes", _UNCLEAR)):
        row = db.row(sql)
        number = {"count": row["count"], "oldest_age_min": db.minutes_since(row["oldest"])}
        health.add(name, number, row["count"] > 0)
    _count_open_runs(db, health)
    amounts = {row["currency"]: round(row["amount"], 6) for row in db.rows(_COST)}
    cost = {"amounts": amounts, "runs_without_a_price": db.row(_NO_PRICE)[0]}
    health.add("cost_today", cost, False)
    return health


def add_parser(groups: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    parser = groups.add_parser("health", help="six numbers and an exit code; reads only (G-07)")
    parser.add_argument("--tenant", required=True, help="tenant id")
    parser.add_argument("--db", required=True, type=Path, help="path of the SQLite database")


def _fail(message: str) -> int:
    print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
    return 2


def read_only_address(path: PurePath) -> str:
    """SQLite takes no server name in an address, so a network path goes into the path part."""
    address = path.as_uri()
    if not address.startswith("file:///"):
        address = address.replace("file://", "file:////", 1)
    return f"{address}?mode=ro"


def run(args: argparse.Namespace, now: Callable[[], datetime] = _utc_now) -> int:
    uri = read_only_address(Path(args.db).resolve())
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                return _fail(f"the database is of a newer program (schema version {version})")
            health = check_health(conn, str(args.tenant), now())
    except (sqlite3.Error, ValueError) as exc:  # ValueError: a time that is none
        return _fail(f"the database cannot be read: {type(exc).__name__}")
    if health is None:
        return _fail("nothing stored for tenant")
    about = {"schema_version": version, "window_days": WINDOW.days}
    print(json.dumps({"tenant_id": str(args.tenant), **about, **health.as_dict()}, sort_keys=True))
    return 1 if health.problems else 0
