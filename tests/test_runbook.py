"""The runbook describes only what exists, and its technical steps work."""

from __future__ import annotations

import inspect
import json
import re
import shlex
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from saf_core.config import CoreSettings
from saf_core.fsm.context import RunContext
from saf_core.fsm.degrade import (
    AI_UNAVAILABLE_MODE,
    DAILY_LIMIT_MODE,
    KILL_SWITCH_MODE,
    LIMIT_NOT_CHECKED_MODE,
    PAID_CALLS_MODE,
    TIME_LIMIT_MODE,
)
from saf_core.fsm.persistence import RunStore
from saf_core.human_cases import cli as case_cli
from saf_core.knowledge import review_queue_cli
from saf_core.knowledge.review_queue import Approval, Feedback, Proposal, ReviewQueue
from saf_core.llm_router.kill_switch import KILL_SWITCH_ENV, OrgKillSwitch
from saf_core.llm_router.upstreams import UpstreamSpec
from saf_core.memory import MemoryManager, NewSummary, TaintedText, TrustLevel, erasure_list
from saf_core.memory import cli as memory_cli
from saf_core.reliability import cli as main_cli
from saf_core.reliability import note_cli
from saf_core.reliability.audit_trail import AuditTrailWriter
from saf_core.reliability.health import check_health
from saf_core.reliability.ledger import ExecutionLedger, LedgerStatus
from saf_core.replies import cli as reply_cli
from saf_core.replies.approvers import ApproverFile
from saf_core.replies.models import Draft, ReplyState, Target
from saf_mcp_server.auth import TOKEN_ENV_DEFAULT, McpSection
from saf_storage_sqlite import Database, init_db
from saf_storage_sqlite.engine import SCHEMA_VERSION
from saf_storage_sqlite.errors import NewerDatabaseError
from saf_testkit.approvers import made_up_approvers

PAGE = Path(__file__).resolve().parents[1] / "docs" / "runbook.md"
TEXT = PAGE.read_text(encoding="utf-8")


def blocks(language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", TEXT, flags=re.MULTILINE | re.DOTALL)


COMMANDS = [line for block in blocks("sh") for line in block.splitlines() if line]
#: Commands named in running text, e.g. `saf-cli reply resolve`: group and command must exist.
MENTIONED = sorted(
    set(re.findall(r"`(?:saf-cli )?((?:reply|audit|dlq|kb|gdpr|note|case) [a-z-]+)`", TEXT))
)
#: These parsers start after the group.
OWN_PARSER = ("reply", "note", "case")


def parser_for(group: str) -> Any:
    if group == "reply":
        return reply_cli._parser()
    if group == "note":
        return note_cli._parser()
    if group == "case":
        return case_cli._parser()
    if group == "kb":
        return review_queue_cli._parser()
    return memory_cli._parser() if group in memory_cli.GROUPS else main_cli._parser()


def parse(command: str) -> Any:
    program, *args = shlex.split(command)
    assert program == "saf-cli", command
    parser = parser_for(args[0])
    # argparse also accepts a shortened option; the page must name the real one
    assert {a.split("=")[0] for a in args if a.startswith("--")} <= _options(parser), command
    return parser.parse_args(args[1:] if args[0] in OWN_PARSER else args)


@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_is_accepted(command: str) -> None:
    parse(command)


def test_a_command_that_does_not_exist_is_found() -> None:
    assert len(COMMANDS) >= 9
    for wrong in ("saf-cli dlq drop --tenant T --db x", "saf-cli audit verify --tenant T --file x"):
        with pytest.raises((SystemExit, AssertionError)):
            parse(wrong)
    with pytest.raises(AssertionError):
        parse("saf-cli audit verify --tenant T --db x --expected-h y")


def _exit_code(args: list[str]) -> Any:
    try:
        return main_cli.main(args)
    except SystemExit as stop:
        return stop.code


def test_no_command_escapes_the_checks(capsys: pytest.CaptureFixture[str]) -> None:
    fences = re.findall(r"^\s*```(\w*)$", TEXT, flags=re.MULTILINE)
    assert {f for f in fences if f} == {"sh", "yaml", "sql", "python", "json", "powershell", "text"}
    prose = re.sub(r"^```.*?^```$", "", TEXT, flags=re.MULTILINE | re.DOTALL)
    named = re.findall(r"saf-(?:cli|mcp-server|testkit)[^`\n]*", prose)
    assert named
    for command in named:
        program, *words = command.split(" --")[0].split()
        assert program == "saf-cli" and not _exit_code([*words, "--help"]), command
        assert set(re.findall(r"--[a-z-]+", command)) <= set(
            re.findall(r"--[a-z-]+", capsys.readouterr().out)
        ), command


def test_every_symptom_names_who_is_called() -> None:
    parts = re.split(r"^## (\d)\. .+$", TEXT, flags=re.MULTILINE)[1:]
    sections = dict(zip(parts[::2], parts[1::2], strict=True))
    for number in "1234567":
        assert re.match(r"\n\n\*\*Call:\*\* \S", sections[number]), number


@pytest.mark.parametrize("words", MENTIONED)
def test_commands_in_the_text_exist(words: str, capsys: pytest.CaptureFixture[str]) -> None:
    group, command = words.split()
    args = [command, "--help"] if group in OWN_PARSER else [group, command, "--help"]
    with pytest.raises(SystemExit) as stop:
        parser_for(group).parse_args(args)
    assert not stop.value.code, words


def test_names_in_the_text_exist() -> None:
    assert "kill_switch_file" in CoreSettings.model_fields
    assert "database" in McpSection.model_fields
    assert f"`{KILL_SWITCH_ENV}=false`" in TEXT
    options = {o for g in ("audit", "gdpr", "note") for o in _options(parser_for(g))}
    for option in set(re.findall(r"`(--[a-z-]+)`", TEXT)):
        assert option in options, option


def test_the_list_of_keys_names_what_the_program_reads() -> None:
    keys = TEXT.split("### All keys")[1].split("\n## ")[0]
    assert f"`{TOKEN_ENV_DEFAULT}`" in keys
    assert "token_env" in McpSection.model_fields and "`token_env`" in keys
    assert "sources" in McpSection.model_fields and "`mcp.sources`" in keys
    assert "api_key_env" in UpstreamSpec.__dataclass_fields__ and "`api_key_env`" in keys


def _options(parser: Any) -> set[str]:
    found = set()
    for action in parser._actions:
        found.update(action.option_strings)
        if isinstance(action.choices, dict):
            for child in action.choices.values():
                found |= _options(child)
    return found


def anchors_of(page: Path) -> set[str]:
    titles = re.findall(r"^#+ (.+)$", page.read_text(encoding="utf-8"), flags=re.MULTILINE)
    return {re.sub(r"[^a-z0-9 -]", "", t.lower()).replace(" ", "-") for t in titles}


def test_links_and_sections_exist() -> None:
    links = [link for link in re.findall(r"\]\(([^)]+)\)", TEXT) if "://" not in link]
    assert links
    for link in links:
        name, _, anchor = link.partition("#")
        page = PAGE.parent / name if name else PAGE
        assert page.is_file(), link
        assert not anchor or anchor in anchors_of(page), link


def test_the_practice_sheet_points_to_existing_sections() -> None:
    sheet = PAGE.with_name("runbook-practice.md").read_text(encoding="utf-8")
    linked = re.findall(r"\]\(runbook\.md#([^)]+)\)", sheet)
    assert linked and set(linked) <= anchors_of(PAGE)
    assert set(re.findall(r"`saf-cli gdpr ([a-z-]+)", sheet)) == {"delete-subject"}


def test_the_switch_block_switches_off(tmp_path: Path) -> None:
    path = tmp_path / "kill_switch.yaml"
    path.write_text("tenants: {TENANT: {ai_enabled: true, customer_replies_enabled: true}}\n")
    switch = OrgKillSwitch(path, env=dict)
    assert switch.is_ai_enabled("TENANT")
    assert not OrgKillSwitch(path, env=lambda: {KILL_SWITCH_ENV: "false"}).is_ai_enabled("TENANT")
    (block,) = (b for b in blocks("yaml") if "ai_enabled" in b)
    path.write_text(block, encoding="utf-8")
    assert not switch.is_ai_enabled("TENANT")
    assert not switch.is_ai_enabled("OTHER")
    assert yaml.safe_load(block)["tenants"]["TENANT"]["customer_replies_enabled"] is False
    path.write_text(block.replace("ai_enabled: false", "ai_enabled: true"), encoding="utf-8")
    assert switch.is_ai_enabled("TENANT")


def _add_step(conn: sqlite3.Connection, key: str, status: str) -> None:
    conn.execute(
        "INSERT INTO execution_ledger (tenant_id, idempotency_key, step_index, payload_hash, "
        "correlation_id, status, created_at, updated_at) VALUES ('T', ?, 0, 'h', ?, ?, 'x', 'x')",
        (key, f"saf-{key}", status),
    )


def first_column(heading: str) -> set[str]:
    """The names in the table of one section."""
    section = TEXT.split(f"\n{heading}", 1)[1].split("\n## ", 1)[0]
    return set(re.findall(r"^\| `([a-z_]+)` \|", section, flags=re.MULTILINE))


def test_the_page_explains_each_number_of_the_health_check(tmp_path: Path) -> None:
    db = init_db(tmp_path / "saf_mcp.sqlite")
    RunStore(db).start("run_1", "TENANT", "t1", "ev1")
    conn = db.connect()
    found = check_health(conn, "TENANT", datetime.now(UTC))
    conn.close()
    # a number of its own only with ``human_cases``, see test_human_cases.py
    expected = {*found.numbers, "questions_of_runs"} if found is not None else set()
    assert first_column("## The daily check") == expected


def test_the_page_explains_each_reason_of_the_list() -> None:
    section = TEXT.split("## Which ticket needs a person", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| (`[^|]+) \|", section, flags=re.MULTILINE)
    named = {name for row in rows for name in re.findall(r"`([a-z_]+)`", row)} - {"reason"}
    assert named == {f"unclear_{what}" for what in ("note", "reply", "change")} | {
        "set_aside",
        "run_without_an_end",
    }


def test_the_flags_exist() -> None:
    shown = first_column("## 5. ")
    assert shown == {
        KILL_SWITCH_MODE,
        AI_UNAVAILABLE_MODE,
        "prompt_prefix_leak",
        PAID_CALLS_MODE,
        DAILY_LIMIT_MODE,
        LIMIT_NOT_CHECKED_MODE,
        TIME_LIMIT_MODE,
    }
    source = Path(inspect.getfile(RunContext)).read_text(encoding="utf-8")
    assert all(f'"{flag}"' in source for flag in shown - {AI_UNAVAILABLE_MODE})


def query(table: str) -> str:
    (found,) = [block for block in blocks("sql") if f"FROM {table}\n" in block]
    return found


def verify(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, dict[str, Any]]:
    code = main_cli.main(["audit", "verify", "--tenant", "TENANT", *args])
    return code, json.loads(capsys.readouterr().out)


def test_the_query_shows_exactly_the_open_writes(tmp_path: Path) -> None:
    conn = init_db(tmp_path / "saf_mcp.sqlite").connect()
    for status in LedgerStatus:
        _add_step(conn, status.value, status.value)
    shown = {row["status"] for row in conn.execute(query("execution_ledger"))}
    conn.close()
    assert shown == {s.value for s in LedgerStatus} - {"SUCCEEDED", "FAILED"}


def test_the_query_shows_failed_runs(tmp_path: Path) -> None:
    conn = init_db(tmp_path / "saf_mcp.sqlite").connect()
    for run, error, end in (("ok", None, "y"), ("failed", "NETWORK", "y"), ("killed", None, None)):
        conn.execute(
            "INSERT INTO workflow_runs (run_id, tenant_id, ticket_id, fsm_state, error_code, "
            "started_at, finished_at) VALUES (?, 'TENANT', ?, 'DONE', ?, 'x', ?)",
            (run, run, error, end),
        )
    shown = [row["ticket_id"] for row in conn.execute(query("workflow_runs"))]
    conn.close()
    assert shown == ["failed", "killed"]


def test_the_saved_end_of_the_chain_finds_a_deleted_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "saf_mcp.sqlite"
    db = init_db(path)
    _add_audit(db, "one", "two")
    conn = db.connect()
    head, count = conn.execute(query("audit_trail_decisions")).fetchone()
    newest = conn.execute("SELECT entry_hash FROM audit_trail_decisions WHERE seq = 2").fetchone()
    assert head == newest[0]
    saved = ("--db", str(path), "--expected-head", head, "--expected-count", str(count))
    code, report = verify(capsys, *saved)
    assert (code, count) == (0, 2)
    section = TEXT.split("## 3. ")[1].split("## 4. ")[0]
    for field in re.findall(r"`\"?([a-z_]+(?:_ok|_id|_ids))\"?(?:: false)?`", section):
        assert field in report, field
    conn.execute("DROP TRIGGER audit_trail_decisions_no_delete")
    conn.execute("DELETE FROM audit_trail_decisions WHERE seq = 2")
    conn.close()
    assert verify(capsys, "--db", str(path))[0] == 0  # not noticed without the saved end
    code, report = verify(capsys, *saved)
    assert (code, report["chain_ok"], report["anchor_ok"]) == (1, True, False)


def test_a_database_in_use_is_backed_up_and_restored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "saf_mcp.sqlite"
    db = init_db(path)
    live = db.connect()  # stays open: the newest rows are only in the -wal file
    live.execute("PRAGMA wal_autocheckpoint=0")
    _add_audit(db, "one", "two")
    _add_step(live, "in-wal", "SUCCEEDED")
    assert path.with_name("saf_mcp.sqlite-wal").stat().st_size > 0
    (code,) = blocks("python")
    exec(compile(code, str(PAGE), "exec"), {})  # noqa: S102 - our own page
    backup = tmp_path / capsys.readouterr().out.strip()
    live.close()

    lost = tmp_path / "lost"
    lost.mkdir()
    for file in tmp_path.glob("saf_mcp.sqlite*"):
        file.rename(lost / file.name)
    backup.rename(path)
    code_, report = verify(capsys, "--db", str(path))
    assert (code_, report["entries"]) == (0, 2)
    restored = init_db(path).connect()
    keys = [row["idempotency_key"] for row in restored.execute("SELECT * FROM execution_ledger")]
    restored.close()
    assert keys == ["in-wal"]


def test_the_way_back_from_a_newer_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "saf_mcp.sqlite"
    db = init_db(path)
    _add_audit(db, "before")
    (code,) = blocks("python")
    exec(compile(code, str(PAGE), "exec"), {})  # noqa: S102 - our own page
    backup = tmp_path / capsys.readouterr().out.strip()

    _add_audit(db, "after")
    with closing(db.connect()) as newer:  # what the first start of a newer version leaves behind
        newer.execute("CREATE TABLE of_a_newer_version (x)")
        newer.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    with pytest.raises(NewerDatabaseError, match="a backup made before the upgrade"):
        init_db(path)
    with closing(db.connect()) as untouched:
        assert untouched.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION + 1

    evidence = tmp_path / "evidence"
    evidence.mkdir()
    for file in tmp_path.glob("saf_mcp.sqlite*"):
        if not file.name.endswith(".last-write"):
            file.rename(evidence / file.name)
    backup.rename(path)
    assert verify(capsys, "--db", str(path))[0] == 0
    init_db(path)
    status, report = verify(capsys, "--db", str(path))
    assert (status, report["entries"]) == (0, 1)


def test_an_earlier_backup_is_never_overwritten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    init_db(tmp_path / "saf_mcp.sqlite")
    (code,) = blocks("python")
    fixed = re.sub(r"\{datetime\.now.*?Z\}", "same", code)
    assert fixed != code
    earlier = tmp_path / "backup-same.sqlite"
    earlier.write_bytes(b"earlier")
    with pytest.raises(FileExistsError):
        exec(compile(fixed, str(PAGE), "exec"), {})  # noqa: S102 - our own page
    assert earlier.read_bytes() == b"earlier"


def _add_audit(db: Database, *runs: str) -> None:
    for run in runs:
        AuditTrailWriter(db).append("TENANT", "HITL_PAUSE", {"outcome": "HITL_PAUSE"}, run_id=run)


def examples(command: str) -> list[Any]:
    """The JSON examples between the block with ``command`` and the next block of commands."""
    after = TEXT.split(f"\nsaf-cli {command} ", 1)[1].split("```", 1)[1].split("```sh")[0]
    return [json.loads(e) for e in re.findall(r"^```json\n(.*?)^```$", after, re.M | re.S)]


def assert_shown(shown: Any, real: Any) -> None:
    """Every field of the example exists in the real output; free texts, ids and numbers differ."""
    assert type(shown) is type(real), (shown, real)
    if isinstance(shown, dict):
        assert shown.keys() <= real.keys(), shown.keys() - real.keys()
        for name, value in shown.items():
            assert_shown(value, real[name])
            if name in ("state", "status", "error_code", "next_step"):
                assert value == real[name]
    elif isinstance(shown, list):
        assert len(shown) == len(real)
        for one, other in zip(shown, real, strict=True):
            assert_shown(one, other)
    elif isinstance(shown, bool):
        assert shown == real


def run_cli(capsys: pytest.CaptureFixture[str], command: str, path: Path, *extra: str) -> Any:
    args = [*command.split(), "--tenant", "TENANT", "--db", str(path), *extra]
    assert main_cli.main(args) == 0
    return json.loads(capsys.readouterr().out)


def test_the_expected_output_is_what_the_program_prints(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "saf_mcp.sqlite"
    db = init_db(path)
    [approver] = made_up_approvers(tmp_path / "approvers.json", "staff_1")
    queue = ReviewQueue(db)
    queue.approvers = ApproverFile(tmp_path / "approvers.json")
    feedback = queue.record_feedback("TENANT", Feedback("corrected_draft", {}))
    proposal = Proposal(title="Tip", body="Body.", acl_scope="support")
    kb_id = queue.propose("TENANT", feedback, proposal).chunk_id
    queue.approve("TENANT", kb_id, Approval("lead", datetime.now(UTC)), approver)
    conn = db.connect()
    for run, state in (("r1", "DONE"), ("r2", "DONE"), ("r3", "DEAD_LETTER")):
        conn.execute(
            "INSERT INTO workflow_runs (run_id, tenant_id, trigger_event_id, ticket_id, fsm_state, "
            "error_code, started_at) VALUES (?, 'TENANT', 'e', 't', ?, 'TICKET_PARSE_ERROR', "
            "'2026-12-01T00:00:00+00:00')",
            (run, state),
        )
    conn.close()

    listed, removed = examples("kb deprecate")
    assert_shown(listed, run_cli(capsys, "kb list", path, "--status", "active"))
    assert_shown(removed, run_cli(capsys, "kb deprecate", path, "--id", kb_id))
    assert run_cli(capsys, "kb list", path, "--status", "active")["result"] == []
    (intact,) = examples("audit verify")
    assert_shown(intact, run_cli(capsys, "audit verify", path))
    (dead,) = examples("dlq list")
    assert_shown(dead, run_cli(capsys, "dlq list", path))
    main_cli.main(["health", "--tenant", "TENANT", "--db", str(path)])
    after = TEXT.split("## Which ticket needs a person", 1)[1]
    listed = json.loads(after.split("```json\n", 1)[1].split("```", 1)[0])
    assert_shown(listed, json.loads(capsys.readouterr().out)["needs_a_person"])
    (released,) = examples("dlq replay")
    assert_shown(released, run_cli(capsys, "dlq replay", path, "--run-id", "r3"))
    assert run_cli(capsys, "dlq list", path) == []


def test_the_expected_output_of_reply_list() -> None:
    (shown,) = examples("reply check")
    now = datetime.now(UTC)
    values: dict[str, Any] = dict.fromkeys(Draft.__dataclass_fields__, "x")
    values |= {"target": Target.__new__(Target), "state": ReplyState.AMBIGUOUS, "doubts": ()}
    values |= {"created_at": now, "expires_at": now, "updated_at": now}
    records: Any = SimpleNamespace(store=SimpleNamespace(approval_shown=lambda _draft: None))
    assert_shown(shown, [reply_cli._summary(Draft(**values), records)])
    assert set(reply_cli._DONE) == {ReplyState.SENT, ReplyState.CANCELLED}


def test_a_restore_is_noticed_and_the_erasures_are_repeated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "other").mkdir()
    copy = ("--erasure-copy", str(tmp_path / "other" / "saf_erasures.jsonl"))
    path = tmp_path / "saf_mcp.sqlite"
    db = init_db(path)
    text = TaintedText("synthetic case", TrustLevel.UNTRUSTED_EXTERNAL)
    MemoryManager(db).write_case_summary("TENANT", NewSummary("subj_A", "s1", text))
    restore = ExecutionLedger(db).restore
    restore.before_write()
    first_start = restore.restored_at()
    (code,) = blocks("python")
    exec(compile(code, str(PAGE), "exec"), {})  # noqa: S102 - our own page
    backup = tmp_path / capsys.readouterr().out.strip()

    (shown,) = examples("gdpr delete-subject")
    person = ("--subject", "subj_A")
    assert_shown(shown, run_cli(capsys, "gdpr delete-subject", path, *person))
    run_cli(capsys, "gdpr delete-subject", path, *person, *copy, "--confirm")
    restore.before_write()

    for ending in ("", "-wal", "-shm"):  # as the page says: the other files stay
        Path(f"{path}{ending}").unlink(missing_ok=True)
    backup.rename(path)
    kept = {f.name for f in tmp_path.glob("saf*")} - {path.name}
    assert kept == set(re.findall(r"^\| `(saf[a-z_.-]+)`", TEXT, flags=re.MULTILINE))

    since = (datetime.now(UTC) - timedelta(hours=1)).isoformat()

    def repeat(*extra: str) -> Any:
        return run_cli(capsys, "gdpr repeat-erasures", path, *copy, "--since", since, *extra)

    (shown,) = examples("gdpr repeat-erasures")
    assert_shown(shown, repeat())
    assert shown["found_again"] == repeat()["found_again"] == 1
    assert repeat("--confirm")["done"] == 1
    assert repeat()["found_again"] == 0
    assert ExecutionLedger(init_db(path)).restore.restored_at() > first_start


def test_the_page_explains_each_problem_of_the_erasure_list(tmp_path: Path) -> None:
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
    files = [tmp_path / folder / "saf_erasures.jsonl" for folder in ("a", "b")]
    listed = erasure_list.ErasureList(tuple(files))
    listed.record("TENANT", "someone@example.test", datetime.now(UTC))
    with files[0].open("a", encoding="utf-8") as out:
        out.write("damaged\n")
    files[1].unlink()
    explained = set(re.findall(r"^   \| `([a-z_]+)` \|", TEXT, flags=re.MULTILINE))
    assert explained == set(listed.read("TENANT", None).problems)
