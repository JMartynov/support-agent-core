"""G-07: ``saf-cli health``: six numbers and an exit code, without a change of the database."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from typing import Any

import pytest
from core_testkit import TENANT, Harness, make_db, rule_based, ticket
from saf_core.fsm.persistence import RunStore
from saf_core.llm_router import spend_cli
from saf_core.reliability import cli, health
from saf_core.reliability.audit_trail import AuditTrailWriter
from saf_storage_sqlite.engine import SCHEMA_VERSION

RUN = {"llm_calls": 1, "action": "AUTO_INTERNAL_NOTE", "outcome": "SUCCEEDED"}
FOUND = {**RUN, "kb_found": 2, "kb_readable": 5}
EMPTY = {**RUN, "kb_found": 0, "kb_readable": 5}


@dataclass
class Site:
    """A database with hand-made runs."""

    folder: Path
    capsys: pytest.CaptureFixture[str]
    count: int = field(default=0)

    def __post_init__(self) -> None:
        self.db = make_db(self.folder)
        self.audit = AuditTrailWriter(self.db)

    def run(self, tenant: str = TENANT, **columns: Any) -> str:
        """An ended run, unless ``finished_at`` says otherwise."""
        self.count += 1
        now = datetime.now(UTC).isoformat()
        row = {"fsm_state": "DONE", "started_at": now, "finished_at": now, **columns}
        run_id = f"run_{self.count}"
        self.insert("workflow_runs", {"run_id": run_id, "tenant_id": tenant, **row})
        return run_id

    def insert(self, table: str, row: dict[str, Any]) -> None:
        marks = ", ".join("?" for _ in row)
        conn = self.db.connect()
        conn.execute(
            f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})",  # noqa: S608
            list(row.values()),
        )
        conn.close()

    def searches(self, *records: dict[str, Any], tenant: str = TENANT) -> None:
        for record in records:
            self.audit.append(tenant, "AUTO_INTERNAL_NOTE", record, self.run(tenant))

    def step(self, status: str, lease_min: int | None = None) -> None:
        self.count += 1
        now = datetime.now(UTC)
        lease = (now + timedelta(minutes=lease_min)).isoformat() if lease_min is not None else None
        row = {"tenant_id": TENANT, "idempotency_key": f"k{self.count}", "step_index": 0}
        times = {"created_at": now.isoformat(), "updated_at": now.isoformat()}
        row |= {"payload_hash": "h", "correlation_id": "c", "status": status, **times}
        self.insert("execution_ledger", {**row, "lease_expires_at": lease})

    def health(self, tenant: str = TENANT) -> tuple[int, dict[str, Any]]:
        code = cli.main(["health", "--tenant", tenant, "--db", str(self.db.path)])
        out = self.capsys.readouterr()
        report: dict[str, Any] = json.loads(out.out or out.err)
        return code, report


@pytest.fixture
def site(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Site:
    return Site(tmp_path, capsys)


def _addresses(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What SQLite is asked to open; nothing is opened."""
    asked: list[str] = []

    def connect(address: str, **_: Any) -> None:
        asked.append(address)
        raise sqlite3.OperationalError("not opened")

    monkeypatch.setattr(sqlite3, "connect", connect)
    return asked


def _ago(**age: float) -> str:
    return (datetime.now(UTC) - timedelta(**age)).isoformat()


def test_one_empty_search_in_two_runs_gives_no_percentage(site: Site) -> None:
    site.searches(EMPTY, FOUND)
    code, report = site.health()
    empty = report["empty_searches"]
    assert (empty["count"], empty["of_runs"], empty["percent"]) == (1, 2, None)
    assert (code, report["problems"]) == (0, [])


def test_from_20_runs_on_there_is_a_percentage_and_too_many_are_a_problem(site: Site) -> None:
    site.searches(*[EMPTY] * 10, *[FOUND] * 9)
    assert site.health()[1]["empty_searches"]["percent"] is None
    site.searches(FOUND)
    code, report = site.health()
    assert (code, report["empty_searches"]["percent"]) == (0, 50.0)
    site.searches(EMPTY)
    code, report = site.health()
    assert (code, report["problems"]) == (1, ["empty_searches"])


def test_an_empty_article_store_fails_at_the_first_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    h = Harness(tmp_path, [ticket("t1", "Export hangs", "It hangs.")], rule_based(), knowledge=[])
    h.run("t1")
    code = cli.main(["health", "--tenant", TENANT, "--db", str(h.db.path)])
    report = json.loads(capsys.readouterr().out)
    assert (code, report["problems"]) == (1, ["empty_searches"])
    assert report["empty_searches"]["articles_readable_in_newest_search"] == 0


def test_a_repaired_import_is_healthy_again(site: Site) -> None:
    site.searches({**EMPTY, "kb_readable": 0}, EMPTY)
    assert site.health()[0] == 0


def test_runs_without_the_numbers_are_not_measured(site: Site) -> None:
    """Older records, runs that never searched, and the chat."""
    chat = {"tool": "save_note", "mode": "mcp_mode_b", "action": "HITL_PAUSE"}
    site.searches(RUN, {**FOUND, "kb_found": None, "kb_readable": None}, chat)
    report = site.health()[1]
    assert report["empty_searches"]["of_runs"] == 0
    assert report["given_to_a_person"] == {"count": 0, "of_runs": 2, "percent": None}
    assert any("chat are not measured" in line for line in report["not_measured"])


def test_hand_overs_are_counted_and_an_echo_is_no_run(site: Site) -> None:
    echo = {**FOUND, "action": None, "outcome": "SKIPPED"}
    site.searches({**FOUND, "action": "HITL_PAUSE"}, FOUND, echo)
    code, report = site.health()
    assert report["given_to_a_person"] == {"count": 1, "of_runs": 2, "percent": None}
    assert code == 0


def test_a_person_who_was_asked_without_a_note_counts(site: Site) -> None:
    asked = {"action": "HITL_PAUSE", "outcome": "AMBIGUOUS", "human_review_reason": "AMBIGUOUS"}
    failed = {"action": None, "outcome": "FAILED", "human_review_reason": "TICKET_PARSE_ERROR"}
    site.searches({**FOUND, **asked}, {**FOUND, **failed})
    assert site.health()[1]["given_to_a_person"]["count"] == 2


@pytest.mark.parametrize("status", ["RECONCILING", "AMBIGUOUS", "PARTIAL_FAILURE"])
def test_one_unclear_write_is_a_problem(site: Site, status: str) -> None:
    site.searches(FOUND)
    site.step("SUCCEEDED")
    site.step("FAILED")
    site.step("PENDING", lease_min=1)  # is being written
    assert site.health()[0] == 0
    site.step(status)
    code, report = site.health()
    assert (code, report["problems"], report["unclear_writes"]["count"]) == (
        1,
        ["unclear_writes"],
        1,
    )


def test_a_write_whose_process_died_is_unclear(site: Site) -> None:
    site.searches(FOUND)
    site.step("PENDING", lease_min=-1)
    assert site.health()[1]["problems"] == ["unclear_writes"]


def test_one_dead_letter_is_a_problem(site: Site) -> None:
    site.run(fsm_state="DEAD_LETTER", error_code="TICKET_PARSE_ERROR")
    code, report = site.health()
    assert (code, report["problems"], report["set_aside"]["count"]) == (1, ["set_aside"], 1)


def test_a_killed_run_is_shown_as_unknown_with_its_age(site: Site) -> None:
    RunStore(site.db).start("run_killed", TENANT, "t1", "ev1")
    code, report = site.health()
    assert report["runs_without_an_end"] == {
        "count": 1,
        "state": "stopped or still working: unknown",
        "oldest_age_min": 0,
        "older_than_window": 0,
    }
    assert code == 0  # it may still work
    site.run(started_at=_ago(hours=3), finished_at=None)
    code, report = site.health()
    assert (code, report["problems"]) == (1, ["runs_without_an_end"])
    assert report["runs_without_an_end"]["oldest_age_min"] == 180


def test_an_older_run_without_an_end_does_not_change_the_exit_code(site: Site) -> None:
    site.run(started_at=_ago(days=8), finished_at=None)
    code, report = site.health()
    assert code == 0
    assert report["runs_without_an_end"]["count"] == 0
    assert report["runs_without_an_end"]["older_than_window"] == 1


def test_the_cost_of_today_keeps_currencies_apart(site: Site) -> None:
    site.run(estimated_cost_usd=0.25, currency="EUR")
    site.run(estimated_cost_usd=0.5, currency="EUR")
    site.run(estimated_cost_usd=1.0, currency="USD")
    site.run(estimated_cost_usd=9.0, currency="USD", started_at=_ago(days=1, minutes=1))
    site.searches(FOUND)
    cost = site.health()[1]["cost_today"]
    assert cost == {"amounts": {"EUR": 0.75, "USD": 1.0}, "runs_without_a_price": 1}


def test_a_run_with_one_unpriced_call_has_no_complete_price(site: Site) -> None:
    priced, unpriced = {"pricing_version": "v1"}, {"pricing_version": None}
    for calls in ([priced, priced], [priced, unpriced], [unpriced, unpriced]):
        record = {**FOUND, "llm_calls": 2, "run_details": {"model_calls": calls}}
        run_id = site.run(estimated_cost_usd=0.25 if priced in calls else None, currency="EUR")
        site.audit.append(TENANT, "AUTO_INTERNAL_NOTE", record, run_id)
    chat = {"action": "HITL_PAUSE", "run_details": {"model_calls": "unknown"}}
    site.audit.append(TENANT, "fsm_run", chat, site.run())
    cost = site.health()[1]["cost_today"]
    assert cost == {"amounts": {"EUR": 0.5}, "runs_without_a_price": 2}


@pytest.mark.parametrize(
    ("provider", "model", "counted"),
    [
        ("ollama", "llama3.1:8b", 0),
        ("ollama", "big:cloud", 1),
        ("ollama", "big:120b-Cloud", 1),
        ("openai_compatible", "m-1", 1),
    ],
)
def test_a_call_of_a_local_model_is_no_missing_price(
    site: Site, provider: str, model: str, counted: int
) -> None:
    paid = {"provider": "anthropic", "model": "m", "pricing_version": "v1"}
    unpriced = {"provider": provider, "model": model, "pricing_version": None}
    for calls in ([unpriced], [paid, unpriced]):
        record = {**FOUND, "llm_calls": len(calls), "run_details": {"model_calls": calls}}
        run_id = site.run(estimated_cost_usd=0.25 if paid in calls else None, currency="EUR")
        site.audit.append(TENANT, "AUTO_INTERNAL_NOTE", record, run_id)
    assert site.health()[1]["cost_today"]["runs_without_a_price"] == 2 * counted


def test_a_tenant_with_an_unclear_reply_only_is_checked(site: Site) -> None:
    site.step("AMBIGUOUS")
    code, report = site.health()
    assert (code, report["problems"]) == (1, ["unclear_writes"])


def test_a_tenant_with_audit_records_only_is_checked(site: Site) -> None:
    site.audit.append(TENANT, "customer_reply", {"ticket_id": "t1", "action": "reply_prepared"})
    assert site.health()[0] == 0


@pytest.mark.parametrize(
    ("path", "address"),
    [
        (PureWindowsPath(r"\\server\share\a b#1.sqlite"), "file:////server/share/a%20b%231.sqlite"),
        (PureWindowsPath(r"C:\data\x.sqlite"), "file:///C:/data/x.sqlite"),
        (PurePosixPath("/data/x.sqlite"), "file:///data/x.sqlite"),
    ],
)
def test_the_address_of_a_network_path_has_no_server_part(path: Any, address: str) -> None:
    """SQLite refuses an address with the name of a server; the test needs no network."""
    assert health.read_only_address(path) == f"{address}?mode=ro"


def test_spend_today_uses_the_same_address(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _addresses(monkeypatch)
    config: Any = SimpleNamespace(database=PureWindowsPath(r"\\server\share\x.sqlite"))
    with pytest.raises(sqlite3.OperationalError):
        spend_cli.spend_today(config, TENANT)
    assert asked == ["file:////server/share/x.sqlite?mode=ro"]


def test_another_tenant_is_not_counted_and_an_unknown_one_is_an_error(site: Site) -> None:
    site.searches(FOUND)
    site.searches({**EMPTY, "kb_readable": 0}, tenant="tenant_other")
    site.run("tenant_other", fsm_state="DEAD_LETTER")
    assert site.health()[0] == 0
    code, report = site.health("tenant_typo")
    assert (code, report["error"]) == (2, "nothing stored for tenant")


def test_it_changes_nothing(site: Site) -> None:
    site.searches(EMPTY)
    conn = site.db.connect()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    before = hashlib.sha256(site.db.path.read_bytes()).hexdigest()
    site.health()
    assert hashlib.sha256(site.db.path.read_bytes()).hexdigest() == before


def test_what_is_no_database_is_an_error_and_not_healthy(
    site: Site, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "empty.sqlite"
    empty.touch()
    for path in (empty, tmp_path / "missing.sqlite"):
        assert cli.main(["health", "--tenant", TENANT, "--db", str(path)]) == 2
    assert "error" in capsys.readouterr().err


@pytest.mark.parametrize("version", [4, SCHEMA_VERSION])
def test_it_names_the_schema_version_also_of_an_older_database(site: Site, version: int) -> None:
    """H-02: a restored backup is older until the program has started once."""
    site.searches(EMPTY)
    conn = site.db.connect()
    conn.execute(f"PRAGMA user_version={version}")
    conn.close()
    code, report = site.health()
    assert (code, report["schema_version"]) == (0, version)


def test_a_database_of_a_newer_program_cannot_be_checked(site: Site) -> None:
    site.searches(EMPTY)
    conn = site.db.connect()
    conn.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    conn.close()
    code, report = site.health()
    assert code == 2 and "newer" in report["error"]
