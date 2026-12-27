"""T-12 audit_trail_decisions: hash chain, Zero-PII guard, verify CLI (TC-12-10…12, FR-12-08)."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from saf_core.reliability import AuditTrailWriter, AuditZeroPIIViolationError
from saf_core.reliability.cli import main as saf_cli
from saf_storage_sqlite import PersonalDataInAuditError, WriterQueue
from t12_testkit import TENANT, make_db

# Secret-shaped values are assembled at run time, so no file holds a token-looking literal.
PRIVATE_APP_TOKEN = "pat-" + "na1-" + "FAKE0000-0000-0000-0000-000000000000"
DB_URI = "mongodb" + "+srv://" + "FAKE_user:FAKE_pass" + "@cluster0.example.test/db"


def fields(n: int) -> dict[str, object]:
    return {
        "input_snapshot_hash": f"{n:064x}",
        "subject_ref": f"subj_{n}",
        "prompt_version": "triage.v1",
        "model_id": "fake-model",
        "tool_trace_ref": f"trace_{n}",
        "grounding_verdict": "PASS",
        "policy_verdict": "AUTO_INTERNAL_NOTE",
        "approved_by": None,
    }


def write_five(tmp_path: Path) -> tuple[AuditTrailWriter, list[str]]:
    trail = AuditTrailWriter(make_db(tmp_path))
    hashes = [
        trail.append(TENANT, "AUTO_INTERNAL_NOTE", fields(n), run_id=f"r{n}") for n in range(5)
    ]
    return trail, hashes


# ------------------------------------------------------------------ TC-12-10 / EC-12-03
def test_tc_12_10_chain_verifies_then_reports_tampered_row(tmp_path: Path) -> None:
    trail, hashes = write_five(tmp_path)
    assert len(set(hashes)) == 5
    before = trail.verify_chain(TENANT)
    assert before.ok and before.entries == 5 and before.first_broken_decision_id is None
    conn = trail.db.connect("ledger")
    try:
        seqs = [r[0] for r in conn.execute("SELECT seq FROM audit_trail_decisions ORDER BY seq")]
        conn.execute("DROP TRIGGER audit_trail_decisions_no_update")  # simulate a file edit
        tampered = json.dumps({**fields(1), "policy_verdict": "BLOCK"}, sort_keys=True)
        conn.execute(
            "UPDATE audit_trail_decisions SET decision_json = ? WHERE seq = ?", (tampered, seqs[1])
        )
    finally:
        conn.close()
    after = trail.verify_chain(TENANT)
    assert not after.ok and after.first_broken_decision_id == seqs[1]


def test_first_entry_links_to_genesis(tmp_path: Path) -> None:
    trail, _ = write_five(tmp_path)
    conn = trail.db.connect()
    try:
        first = conn.execute("SELECT prev_hash FROM audit_trail_decisions ORDER BY seq").fetchone()
    finally:
        conn.close()
    assert first[0] == "0" * 64  # the storage layer's genesis marker (see T-12 notes)


# ------------------------------------------------------------------ TC-12-11 / EC-12-06
@pytest.mark.parametrize("use_queue", [True, False])
def test_tc_12_11_parallel_appends_form_one_linear_chain(tmp_path: Path, use_queue: bool) -> None:
    db = make_db(tmp_path)
    queue = WriterQueue(db) if use_queue else None
    trail = AuditTrailWriter(db, writer=queue)
    errors: list[BaseException] = []

    def append(n: int) -> None:
        try:
            trail.append(TENANT, "HITL_PAUSE", fields(n), run_id=f"r{n}")
        except BaseException as exc:  # noqa: BLE001 - collected for the assertion
            errors.append(exc)

    threads = [threading.Thread(target=append, args=(n,)) for n in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if queue is not None:
        queue.close()
    assert errors == []
    verdict = trail.verify_chain(TENANT)
    assert verdict.ok and verdict.entries == 10
    conn = db.connect()
    try:
        prevs = [r[0] for r in conn.execute("SELECT prev_hash FROM audit_trail_decisions")]
    finally:
        conn.close()
    assert len(set(prevs)) == 10  # no two entries share a predecessor: no fork


# ------------------------------------------------------------------ TC-12-12 / EC-12-04
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("approved_by", "user@company.com"),
        ("tool_trace_ref", PRIVATE_APP_TOKEN),
        ("tool_trace_ref", DB_URI),
        ("subject_ref", "https://" + "FAKE_user:FAKE_pw" + "@host.example.test/x"),
        ("model_id", "sk-" + "FAKE0123abcdefghijklmnop"),  # token-like: has a digit (R7-3)
        ("tool_trace_ref", "4111 1111 1111 1111"),
        ("approved_by", "-" * 5 + "BEGIN PRIVATE KEY" + "-" * 5),
        ("tool_trace_ref", "Bearer " + "FAKEtokenvalue123456"),
    ],
)
def test_tc_12_12_pii_or_secret_is_refused_and_not_written(
    tmp_path: Path, field: str, value: str
) -> None:
    trail = AuditTrailWriter(make_db(tmp_path))
    with pytest.raises(AuditZeroPIIViolationError) as info:
        trail.append(TENANT, "AUTO_INTERNAL_NOTE", {**fields(0), field: value})
    assert value not in str(info.value)  # the error itself carries no raw value
    assert isinstance(info.value, PersonalDataInAuditError)
    assert trail.verify_chain(TENANT).entries == 0


def test_nested_values_and_unknown_fields_are_refused(tmp_path: Path) -> None:
    trail = AuditTrailWriter(make_db(tmp_path))
    with pytest.raises(AuditZeroPIIViolationError):
        trail.append(TENANT, "BLOCK", {"reasons": ["ok", {"x": "user@company.com"}]})
    with pytest.raises(AuditZeroPIIViolationError):
        trail.append(TENANT, "BLOCK", {"body": "raw ticket text"})  # not an allowlisted field
    with pytest.raises(AuditZeroPIIViolationError):
        trail.append(TENANT, "bad type!", {})


def test_ordinary_ids_hashes_and_codes_pass(tmp_path: Path) -> None:
    trail = AuditTrailWriter(make_db(tmp_path))
    trail.append(
        TENANT,
        "AMBIGUOUS",
        {
            "ticket_id": "1234567890",
            "correlation_id": "saf-0123456789abcdef01234567",
            "reasons": ["topic_risk:LOW", "AMBIGUOUS_WRITE_OUTCOME"],
            "kb_ids": ["kb_dns_srv_01"],
            "text_hash": "ab" * 8,
            "llm_calls": 3,
            "completed_steps": [0],
        },
    )
    assert trail.verify_chain(TENANT).ok


# ------------------------------------------------------------------ FR-12-08 / AC-12-04 CLI
def test_cli_audit_verify_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    trail, _ = write_five(tmp_path)
    db_path = str(trail.db.path)
    assert saf_cli(["audit", "verify", "--tenant", TENANT, "--db", db_path]) == 0
    ok = json.loads(capsys.readouterr().out)
    assert ok["ok"] and ok["entries"] == 5 and ok["pii_violation_decision_ids"] == []
    conn = trail.db.connect()
    try:
        conn.execute("DROP TRIGGER audit_trail_decisions_no_update")
        conn.execute("UPDATE audit_trail_decisions SET decision_json = '{}' WHERE seq = 3")
    finally:
        conn.close()
    assert saf_cli(["audit", "verify", "--tenant", TENANT, "--db", db_path]) == 1
    broken = json.loads(capsys.readouterr().out)
    assert not broken["ok"] and broken["first_broken_decision_id"] == 3


def test_cli_reports_raw_pii_found_in_stored_rows(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from saf_storage_sqlite import append_decision

    db = make_db(tmp_path)
    conn = db.connect("ledger")
    try:  # written around the guard, e.g. by an older version
        append_decision(
            conn, tenant_id=TENANT, decision_type="x", decision={"t": PRIVATE_APP_TOKEN}
        )
    finally:
        conn.close()
    assert saf_cli(["audit", "verify", "--tenant", TENANT, "--db", str(db.path)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["chain_ok"] and report["pii_violation_decision_ids"] == [1]
    assert PRIVATE_APP_TOKEN not in json.dumps(report)


def test_cli_missing_database_is_an_error(tmp_path: Path) -> None:
    assert saf_cli(["audit", "verify", "--tenant", TENANT, "--db", str(tmp_path / "no.db")]) == 2
