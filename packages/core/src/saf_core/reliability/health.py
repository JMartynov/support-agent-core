"""``saf-cli health --config saf.yaml``, or ``--tenant <id> --db <path>``: is it getting worse?

Numbers of one tenant as JSON; IDs and texts are never shown. The database is opened read-only.
Exit 0: nothing found, 1: ``problems`` names what a person must look at, 2: it cannot be checked
(usage error, no database, a tenant without any run, write or audit record). If only the file of the
replies or of the ticket changes cannot be read, the report is shown, with exit 2.

- ``schema_version`` is the one of the database: an older one is upgraded at the next start of the
  program, and one of a newer program cannot be checked.
- A dead-lettered event and a write with an unclear outcome are a problem at once.
- So is a search without a single readable article: the import is broken, whatever was asked.
- A newest search that failed is a problem: nobody knows what the articles say.
- ``held_articles`` look like an instruction to an AI and wait for a person (``saf-cli kb held``).
- ``needs_a_person`` names the ticket behind each of these findings, see ``needs_person``.
- With ``--config`` the replies and ticket changes in their own databases are looked at, too.
- A run that was stopped counts no longer when a later run for the same event did its work, or when
  a person settled the note of its ticket.
- Shares are numbers only until ``MIN_RUNS`` runs: one empty search of two says nothing.
- Nobody knows whether a run without an end has stopped or still works (there is no heartbeat). It
  is a problem after ``GRACE_MIN``, and no longer after ``WINDOW``.
- ``approvals`` is beside these numbers and never a problem, see ``approval_counts``.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath

from saf_storage_sqlite.engine import SCHEMA_VERSION

from . import needs_person
from .approval_counts import count_approvals
from .needs_person import Commands, DraftTable, Item

MIN_RUNS = 20
WINDOW = timedelta(days=7)
#: A run needs minutes, never an hour. Without this, every check during normal work would fail.
GRACE_MIN = 60
MAX_EMPTY_PERCENT = 50
MOST_ARTICLES = 20
UNKNOWN = "stopped or still working: unknown"
NOT_MEASURED = (
    "The searches and hand-overs of the chat are not measured. Its writes and open runs are.",
    "Failed runs: see the runbook, section 6.",
    "The cost is an estimate for ended runs. Failed calls are only in saf-cli spend today.",
    "Of the local models, only those of Ollama are known to cost nothing; others need a price.",
)

#: Only an automatic run has ``llm_calls`` in its record; ``kb_found`` is missing in older ones.
#: A suppressed echo or an event that was set aside before did no work, so it is no run here.
_RUNS = """
SELECT COUNT(*) AS runs, COUNT(readable) AS searched,
       COUNT(*) FILTER (WHERE found = 0) AS empty, COUNT(failed) AS failed,
       (SELECT failed FROM runs WHERE failed IS NOT NULL OR readable IS NOT NULL
        ORDER BY seq DESC LIMIT 1) AS failed_newest,
       COUNT(*) FILTER (WHERE action = 'HITL_PAUSE' OR review IS NOT NULL) AS person,
       (SELECT readable FROM runs WHERE readable IS NOT NULL ORDER BY seq DESC LIMIT 1) AS readable
FROM runs WHERE action IS NOT NULL OR outcome NOT IN ('SKIPPED', 'SUCCEEDED')
"""
_AUTOMATIC = """
WITH runs AS (
    SELECT seq, json_extract(decision_json, '$.kb_found') AS found,
           json_extract(decision_json, '$.kb_readable') AS readable,
           json_extract(decision_json, '$.kb_search_failed') AS failed,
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
_UNCLEAR = f"""
SELECT COUNT(*) AS count, MIN(updated_at) AS oldest FROM execution_ledger
WHERE {needs_person.UNCLEAR_STEP}
"""  # noqa: S608 - a constant of this program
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
_HAS_HELD = "SELECT EXISTS (SELECT 1 FROM sqlite_master WHERE name = 'held_articles')"
_HELD = """
SELECT chunk_id, since FROM held_articles WHERE tenant_id = :tenant AND state = 'held'
ORDER BY since, chunk_id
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
    items: list[Item] = field(default_factory=list)
    #: Runs without an end that are too old for the list. Nobody has settled them.
    expired: set[str] = field(default_factory=set)
    #: Items that are cases already, stored by their run.
    asked: set[str] = field(default_factory=set)

    def add(self, name: str, number: object, problem: bool) -> None:
        self.numbers[name] = number
        if problem:
            self.problems.append(name)

    def as_dict(self) -> dict[str, object]:
        checked = {"ok": not self.problems, "problems": self.problems}
        listed = needs_person.shown(self.items)
        return {**checked, **self.numbers, **listed, "not_measured": list(NOT_MEASURED)}


@dataclass(frozen=True)
class _Database:
    """Reads for one tenant at one time."""

    conn: sqlite3.Connection
    tenant: str
    now: datetime

    def row(self, sql: str) -> sqlite3.Row:
        found: sqlite3.Row = self.rows(sql)[0]
        return found

    def rows(self, sql: str, **more: str) -> list[sqlite3.Row]:
        midnight = self.now.replace(hour=0, minute=0, second=0, microsecond=0)
        times = {"now": self.now, "since": self.now - WINDOW, "today": midnight}
        params = {name: value.isoformat() for name, value in times.items()}
        return self.conn.execute(sql, {"tenant": self.tenant, **params, **more}).fetchall()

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
    failed = _share(row["failed"], row["searched"] + row["failed"])
    health.add("failed_searches", failed, bool(row["failed_newest"]))
    # How many tickets need a person depends on the policy, so there is no limit for it.
    health.add("given_to_a_person", _share(row["person"], row["runs"]), False)


def _count_held_articles(db: _Database, health: Health) -> None:
    """Articles are no tickets, so they are not in ``needs_a_person``."""
    if not db.row(_HAS_HELD)[0]:  # a database from before version 7
        return
    rows = db.rows(_HELD)
    number = {
        "count": len(rows),
        "oldest_age_min": db.minutes_since(rows[0]["since"]) if rows else None,
        "articles": [row["chunk_id"] for row in rows[:MOST_ARTICLES]],
    }
    health.add("held_articles", number, bool(rows))


def _count_open_runs(db: _Database, health: Health) -> list[sqlite3.Row]:
    """The runs that still count, oldest first."""
    since = (db.now - WINDOW).isoformat()
    found = needs_person.runs_without_an_end(db.rows)
    runs = [run for run in found if run["since"] >= since]
    health.expired = {run["id"] for run in found if run["since"] < since}
    age = db.minutes_since(runs[0]["since"]) if runs else None
    number = {
        "count": len(runs),
        "state": UNKNOWN if runs else None,
        "oldest_age_min": age,
        "older_than_window": len(found) - len(runs),
    }
    health.add("runs_without_an_end", number, age is not None and age >= GRACE_MIN)
    return runs


def check_health(
    conn: sqlite3.Connection, tenant_id: str, now: datetime, commands: Commands | None = None
) -> Health | None:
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
    _count_held_articles(db, health)
    stopped = _count_open_runs(db, health)
    amounts = {row["currency"]: round(row["amount"], 6) for row in db.rows(_COST)}
    cost = {"amounts": amounts, "runs_without_a_price": db.row(_NO_PRICE)[0]}
    health.add("cost_today", cost, False)
    health.add("approvals", count_approvals(db.rows), False)
    how = commands or Commands(tenant_id, "PATH")
    health.items = needs_person.in_main_database(db.rows, db.minutes_since, how, stopped, GRACE_MIN)
    return health


def add_parser(groups: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    text = "numbers, what needs a person, and an exit code; reads only"
    parser = groups.add_parser("health", help=text)
    parser.add_argument("--config", type=Path, help="saf.yaml; replaces --tenant and --db")
    parser.add_argument("--tenant", help="tenant id")
    parser.add_argument("--db", type=Path, help="path of the SQLite database")


@dataclass(frozen=True)
class Place:
    """What is looked at. Without ``saf.yaml`` nobody knows where the replies are."""

    tenant: str
    database: Path
    config: Path | None = None
    drafts: tuple[tuple[Path, DraftTable], ...] = ()
    #: Where automatic runs store what only they know (``human_cases``).
    cases: Path | None = None

    @property
    def commands(self) -> Commands:
        return Commands(self.tenant, str(self.database), str(self.config or "saf.yaml"))


def _place(args: argparse.Namespace) -> Place | None:
    """``None``: a usage error."""
    if args.config is None:
        return Place(str(args.tenant), args.db) if args.tenant and args.db else None
    return None if args.tenant or args.db else place_of(args.config)


def place_of(path: Path) -> Place:
    # Only here: the numbers alone must not depend on the settings of replies and changes.
    from ..changes.config import load_changes_config
    from ..changes.models import UNSETTLED as OPEN_CHANGES
    from ..config import load_config
    from ..human_cases.config import load_human_cases_config
    from ..replies.cli import identity
    from ..replies.config import load_replies_config
    from ..replies.models import UNSETTLED as OPEN_REPLIES

    config = load_config(path)
    auth, database = identity(config)
    replies = DraftTable(
        "reply_drafts", "reply_id", "unclear_reply", "unclear_replies", OPEN_REPLIES
    )
    changes = DraftTable(
        "ticket_changes", "change_id", "unclear_change", "unclear_changes", OPEN_CHANGES
    )
    where = (
        (load_replies_config(config).database, replies),
        (load_changes_config(config).database, changes),
    )
    human = load_human_cases_config(config)
    cases = human.database if human.enabled else None
    return Place(auth.tenant_id, database, path, where, cases)


def _fail(message: str) -> int:
    print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
    return 2


def read_only_address(path: PurePath) -> str:
    """SQLite takes no server name in an address, so a network path goes into the path part."""
    address = path.as_uri()
    if not address.startswith("file:///"):
        address = address.replace("file://", "file:////", 1)
    return f"{address}?mode=ro"


def _connect(path: Path) -> closing[sqlite3.Connection]:
    conn = sqlite3.connect(read_only_address(path.resolve()), uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def _add_drafts(health: Health, place: Place, now: datetime) -> list[str]:
    """The files that cannot be read. One that does not exist: nothing was ever prepared."""
    unreadable = []
    for path, where in place.drafts:
        if not path.is_file():
            continue
        try:
            with _connect(path) as conn:
                minutes_since = _Database(conn, place.tenant, now).minutes_since
                found = needs_person.open_drafts(conn, place.tenant, where, minutes_since)
        except (sqlite3.Error, ValueError):
            unreadable.append(str(path))
            health.add(where.number, "the file cannot be read", True)
            continue
        settle = place.commands.reply if where.id_column == "reply_id" else place.commands.change
        items = [replace(item, settle_with=settle(item.id, state)) for item, state in found]
        health.items += items
        oldest = max((item.age_min for item in items), default=None)
        health.add(where.number, {"count": len(items), "oldest_age_min": oldest}, bool(items))
    return unreadable


def _add_questions(health: Health, place: Place, now: datetime) -> list[str]:
    """Like ``_add_drafts``: the file, if it cannot be read."""
    if place.cases is None or not place.cases.is_file():
        return []
    try:
        with _connect(place.cases) as conn:
            minutes_since = _Database(conn, place.tenant, now).minutes_since
            items = needs_person.open_questions(conn, place.tenant, place.commands, minutes_since)
    except (sqlite3.Error, ValueError):
        health.add("questions_of_runs", "the file cannot be read", True)
        return [str(place.cases)]
    health.items += items
    health.asked = {item.id for item in items}
    oldest = max((item.age_min for item in items), default=None)
    number = {"count": len(items), "oldest_age_min": oldest}
    health.add("questions_of_runs", number, bool(items))
    return []


class NotCheckedError(Exception):
    """Nothing can be said. The message holds no text of a ticket."""


@dataclass(frozen=True)
class Look:
    health: Health
    schema_version: int
    #: Files that could not be read: their tickets are missing in the list.
    unreadable: tuple[str, ...]


def look(place: Place, now: datetime) -> Look:
    """The one list of what needs a person, for ``health`` and for ``case update``."""
    if not place.database.is_file():
        raise NotCheckedError("database not found")
    try:
        return _look(place, now.astimezone(UTC))
    except NotCheckedError:
        raise
    except Exception as exc:  # noqa: BLE001 - a monitor needs exit code 2, never 1
        raise NotCheckedError(f"the database cannot be read: {type(exc).__name__}") from None


def _look(place: Place, moment: datetime) -> Look:
    with _connect(place.database) as conn:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            message = f"the database is of a newer program (schema version {version})"
            raise NotCheckedError(message)
        health = check_health(conn, place.tenant, moment, place.commands)
    if health is None:
        raise NotCheckedError("nothing stored for tenant")
    unreadable = [*_add_drafts(health, place, moment), *_add_questions(health, place, moment)]
    return Look(health, version, tuple(unreadable))


def run(args: argparse.Namespace, now: Callable[[], datetime] = _utc_now) -> int:
    try:
        place = _place(args)
    except Exception as exc:  # noqa: BLE001 - a monitor needs exit code 2, never 1
        return _fail(f"the configuration cannot be used: {type(exc).__name__}")
    if place is None:
        return _fail("give either --config, or --tenant and --db")
    try:
        found = look(place, now())
    except NotCheckedError as exc:
        return _fail(str(exc))
    health = found.health
    about = {"schema_version": found.schema_version, "window_days": WINDOW.days}
    print(json.dumps({"tenant_id": place.tenant, **about, **health.as_dict()}, sort_keys=True))
    if found.unreadable:
        return _fail(f"cannot be read: {', '.join(found.unreadable)}")
    return 1 if health.problems else 0
