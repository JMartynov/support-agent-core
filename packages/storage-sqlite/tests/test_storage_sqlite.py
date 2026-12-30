"""Storage tests."""

from __future__ import annotations

import sqlite3
import threading
from functools import partial
from pathlib import Path

import pytest
from saf_storage_sqlite import (
    TABLES,
    FTS5UnavailableError,
    IdempotencyPayloadMismatchError,
    PersonalDataInAuditError,
    UnsafeFilesystemError,
    WriterQueue,
    append_decision,
    chain_head,
    delete_subject_data,
    detect_fs_type,
    get_workflow_run,
    init_db,
    insert_ledger_step,
    insert_workflow_run,
    search_knowledge,
    upsert_knowledge_chunk,
    verify_hash_chain,
)
from saf_storage_sqlite.engine import SCHEMA_VERSION, Database

LOCAL_FS = lambda _p: "ext4"  # noqa: E731


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return init_db(tmp_path / "saf.db", fs_type_detector=LOCAL_FS)


def _user_tables(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    shadow = ("knowledge_fts_", "sqlite_")
    return {r[0] for r in rows if not r[0].startswith(shadow)}


def test_tc_04_04_init(db: Database) -> None:
    conn = db.connect()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
    assert _user_tables(conn) == set(TABLES) | {
        "held_articles",
        "knowledge_fts",
        "model_spend",
        "restore_state",
    }
    assert len(TABLES) == 11


def test_init_is_idempotent(tmp_path: Path) -> None:
    init_db(tmp_path / "a.db", fs_type_detector=LOCAL_FS)
    db = init_db(tmp_path / "a.db", fs_type_detector=LOCAL_FS)
    assert db.connect().execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def test_tc_04_05_fts5_missing(tmp_path: Path) -> None:
    with pytest.raises(FTS5UnavailableError, match="FTS5"):
        init_db(tmp_path / "x.db", fs_type_detector=LOCAL_FS, fts5_check=lambda _c: False)


@pytest.mark.parametrize("fs", ["nfs4", "cifs", "smbfs"])
def test_tc_04_06_network_fs_refused(tmp_path: Path, fs: str) -> None:
    with pytest.raises(UnsafeFilesystemError):
        init_db(tmp_path / "x.db", fs_type_detector=lambda _p: fs)
    assert not (tmp_path / "x.db").exists()


def test_tc_04_06_dev_override(tmp_path: Path) -> None:
    init_db(tmp_path / "x.db", fs_type_detector=lambda _p: "nfs4", allow_unsafe_fs=True)


def test_mount_detector_reads_longest_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mounts = tmp_path / "mounts"
    mounts.write_text("/dev/sda1 / ext4 rw 0 0\nsrv:/x /mnt/share nfs4 rw 0 0\n", encoding="utf-8")
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("os.path.realpath", lambda p: str(p).replace("\\", "/"))
    assert detect_fs_type(Path("/mnt/share/saf.db"), mounts) == "nfs4"
    assert detect_fs_type(Path("/home/saf.db"), mounts) == "ext4"


def _ledger_insert(conn: sqlite3.Connection, *, n: int, i: int) -> bool:
    return insert_ledger_step(
        conn,
        tenant_id="t1",
        idempotency_key=f"k{n}",
        step_index=i,
        payload_hash="h",
        correlation_id=f"c{n}-{i}",
    )


def test_tc_04_07_concurrent_writes(db: Database) -> None:
    errors: list[BaseException] = []
    with WriterQueue(db) as writer:

        def worker(n: int) -> None:
            try:
                for i in range(10):
                    writer.submit(partial(_ledger_insert, n=n, i=i)).result()
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert not errors
    assert db.connect().execute("SELECT COUNT(*) FROM execution_ledger").fetchone()[0] == 200


def test_tc_04_08_ledger_composite_key(db: Database) -> None:
    conn = db.connect("ledger")
    for tenant, step in (("t1", 0), ("t1", 1), ("t2", 0)):
        assert insert_ledger_step(
            conn,
            tenant_id=tenant,
            idempotency_key="k1",
            step_index=step,
            payload_hash="h",
            correlation_id="c",
        )
    assert conn.execute("SELECT COUNT(*) FROM execution_ledger").fetchone()[0] == 3
    assert not insert_ledger_step(
        conn,
        tenant_id="t1",
        idempotency_key="k1",
        step_index=0,
        payload_hash="h",
        correlation_id="c",
    )  # idempotent replay


def test_tc_04_09_payload_mismatch(db: Database) -> None:
    conn = db.connect("ledger")
    insert_ledger_step(
        conn,
        tenant_id="t1",
        idempotency_key="k1",
        step_index=0,
        payload_hash="h1",
        correlation_id="c",
    )
    with pytest.raises(IdempotencyPayloadMismatchError):
        insert_ledger_step(
            conn,
            tenant_id="t1",
            idempotency_key="k1",
            step_index=0,
            payload_hash="h2",
            correlation_id="c",
        )


def test_tc_04_10_ledger_synchronous_full(db: Database) -> None:
    assert db.connect("ledger").execute("PRAGMA synchronous").fetchone()[0] == 2


def _chunk(chunk_id: str, **extra: object) -> dict[str, object]:
    base: dict[str, object] = {
        "chunk_id": chunk_id,
        "source_type": "article",
        "visibility": "public",
        "status": "active",
        "language": "en",
        "source_updated_at": "2026-01-01T00:00:00+00:00",
        "title": "Connection timeout",
        "body": "Check the firewall and TLS settings",
    }
    return base | extra


def test_tc_04_11_closed_ticket_rejected(db: Database) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        upsert_knowledge_chunk(db.connect(), "t1", _chunk("k1", source_type="closed_ticket"))


def test_fts_search_respects_status_and_acl(db: Database) -> None:
    conn = db.connect()
    upsert_knowledge_chunk(conn, "t1", _chunk("pub"))
    upsert_knowledge_chunk(conn, "t1", _chunk("draft", status="draft"))
    upsert_knowledge_chunk(
        conn, "t1", _chunk("billing", visibility="internal", acl_scope="billing")
    )
    found = {r["chunk_id"] for r in search_knowledge(conn, "t1", 'firewall" OR *', ["l1"])}
    assert found == {"pub"}
    found = {r["chunk_id"] for r in search_knowledge(conn, "t1", "firewall", ["billing"])}
    assert found == {"pub", "billing"}


def test_tc_04_12_audit_immutability_and_hash_chain(db: Database) -> None:
    conn = db.connect("ledger")
    for i in range(3):
        append_decision(conn, tenant_id="t1", decision_type="route", decision={"step": i})
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("UPDATE audit_trail_decisions SET decision_json = '{}' WHERE seq = 2")
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("DELETE FROM audit_trail_decisions WHERE seq = 2")
    assert verify_hash_chain(conn, "t1")
    conn.execute("DROP TRIGGER audit_trail_decisions_no_update")  # simulate a direct file edit
    conn.execute("""UPDATE audit_trail_decisions SET decision_json = '{"step":9}' WHERE seq = 2""")
    assert not verify_hash_chain(conn, "t1")


def test_audit_refuses_email_addresses(db: Database) -> None:
    with pytest.raises(PersonalDataInAuditError):
        append_decision(
            db.connect(), tenant_id="t1", decision_type="x", decision={"to": "jane@example.test"}
        )


def test_tc_04_13_gdpr_cascade(db: Database) -> None:
    conn = db.connect("ledger")
    for subj in ("subj_A", "subj_B"):
        conn.execute(
            "INSERT INTO message_dag (tenant_id, message_id, subject_ref, blob_ref, "
            "created_at) VALUES ('t1', ?, ?, ?, 'now')",
            (f"m_{subj}", subj, f"blob_{subj}"),
        )
        conn.execute(
            "INSERT INTO case_summaries (tenant_id, summary_id, subject_ref, summary, "
            "created_at) VALUES ('t1', ?, ?, 'summary', 'now')",
            (f"s_{subj}", subj),
        )
        conn.execute(
            "INSERT INTO customer_facts (tenant_id, subject_ref, fact_key, fact_value, "
            "source_of_truth, updated_at) VALUES ('t1', ?, 'plan', 'pro', 'crm', 'now')",
            (subj,),
        )
        upsert_knowledge_chunk(conn, "t1", _chunk(f"k_{subj}", subject_ref=subj))
    append_decision(conn, tenant_id="t1", decision_type="route", decision={"subject": "ref_1"})
    seen: list[list[str]] = []
    refs = delete_subject_data(conn, "t1", "subj_A", on_blob_refs=seen.append)
    assert refs == ["blob_subj_A"] and seen == [["blob_subj_A"]]
    for table in ("message_dag", "case_summaries", "customer_facts", "knowledge_chunks"):
        subjects = {r[0] for r in conn.execute(f"SELECT subject_ref FROM {table}")}  # noqa: S608
        assert subjects == {"subj_B"}, table
    assert {r["chunk_id"] for r in search_knowledge(conn, "t1", "firewall", [])} == {"k_subj_B"}
    assert conn.execute("SELECT COUNT(*) FROM audit_trail_decisions").fetchone()[0] == 1
    assert verify_hash_chain(conn, "t1")


def test_tc_04_14_cost_schema(db: Database) -> None:
    conn = db.connect()
    insert_workflow_run(
        conn,
        {
            "run_id": "r1",
            "tenant_id": "t1",
            "fsm_state": "DONE",
            "estimated_cost_usd": None,
            "pricing_version": "local-1",
        },
    )
    insert_workflow_run(
        conn,
        {
            "run_id": "r2",
            "tenant_id": "t1",
            "fsm_state": "DONE",
            "estimated_cost_usd": 0.0123,
            "currency": "EUR",
            "parent_run_id": "r1",
        },
    )
    run1, run2 = get_workflow_run(conn, "r1"), get_workflow_run(conn, "r2")
    assert run1 is not None and run1["estimated_cost_usd"] is None
    assert run2 is not None and run2["currency"] == "EUR" and run2["parent_run_id"] == "r1"
    with pytest.raises(sqlite3.IntegrityError):  # foreign keys are on
        insert_workflow_run(
            conn, {"run_id": "r3", "tenant_id": "t1", "fsm_state": "X", "parent_run_id": "missing"}
        )


# ------------------------------------------------------------------------- review round 1


def test_concurrent_appends_keep_one_chain(db: Database) -> None:
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        conn = db.connect("ledger")
        try:
            for i in range(25):
                append_decision(conn, tenant_id="t1", decision_type="x", decision={"n": n, "i": i})
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    conn = db.connect()
    assert chain_head(conn, "t1")[1] == 200
    assert verify_hash_chain(conn, "t1")


def test_fork_is_rejected_by_the_database(db: Database) -> None:
    conn = db.connect("ledger")
    append_decision(conn, tenant_id="t1", decision_type="x", decision={"i": 1})
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO audit_trail_decisions (tenant_id, decision_type, decision_json, "
            "created_at, prev_hash, entry_hash) VALUES ('t1', 'x', '{}', 'now', ?, 'other')",
            ("0" * 64,),
        )


def test_tail_truncation_is_detected_with_an_anchor(db: Database) -> None:
    conn = db.connect("ledger")
    for i in range(3):
        append_decision(conn, tenant_id="t1", decision_type="x", decision={"i": i})
    head, count = chain_head(conn, "t1")
    append_decision(conn, tenant_id="t1", decision_type="x", decision={"i": 3})
    assert verify_hash_chain(conn, "t1", expected_head=head, expected_count=count)
    conn.execute("DROP TRIGGER audit_trail_decisions_no_delete")
    conn.execute("DELETE FROM audit_trail_decisions WHERE seq >= 3")  # newest two removed
    assert verify_hash_chain(conn, "t1")  # the chain alone cannot see it
    assert not verify_hash_chain(conn, "t1", expected_head=head)
    conn.execute("DELETE FROM audit_trail_decisions")
    assert not verify_hash_chain(conn, "t1", expected_count=count)


@pytest.mark.parametrize("phone", ["+1 202 555 0143", "+49 (30) 1234-5678", "+447911123456"])
def test_audit_refuses_phone_numbers(db: Database, phone: str) -> None:
    with pytest.raises(PersonalDataInAuditError):
        append_decision(db.connect(), tenant_id="t1", decision_type="x", decision={"call": phone})


@pytest.mark.parametrize(
    "value",
    [
        "2026-12-21",
        "2026-12-21T10:00:00+00:00",
        1734567890,
        "123456789",
        "1 000 000.50",
        "1.2.3.4567890",
        "10-20 30-40",
        "9b2f4e1c-3d5a-4f6b-8c7d-0e1f2a3b4c5d",
        "v+1",
    ],
)
def test_audit_accepts_ordinary_references(db: Database, value: object) -> None:
    append_decision(db.connect(), tenant_id="t1", decision_type="x", decision={"v": value})


def test_audit_accepts_random_uuids(db: Database) -> None:
    import uuid

    conn = db.connect()
    for _ in range(2000):
        append_decision(
            conn, tenant_id="t1", decision_type="x", decision={"ref": str(uuid.uuid4())}
        )


def test_gdpr_respects_tenants_and_caller_transactions(db: Database) -> None:
    conn = db.connect("ledger")
    for tenant in ("t1", "t2"):
        conn.execute(
            "INSERT INTO customer_facts (tenant_id, subject_ref, fact_key, fact_value, "
            "source_of_truth, updated_at) VALUES (?, 'subj_A', 'k', 'v', 'crm', 'now')",
            (tenant,),
        )
        conn.execute(
            "INSERT INTO message_dag (tenant_id, message_id, subject_ref, blob_ref, "
            "created_at) VALUES (?, 'm1', 'subj_A', ?, 'now')",
            (tenant, f"b_{tenant}"),
        )
    called: list[list[str]] = []
    conn.execute("BEGIN IMMEDIATE")
    refs = delete_subject_data(conn, "t1", "subj_A", on_blob_refs=called.append)
    assert refs == ["b_t1"] and called == []  # caller owns the transaction
    conn.execute("ROLLBACK")
    assert conn.execute("SELECT COUNT(*) FROM customer_facts").fetchone()[0] == 2
    delete_subject_data(conn, "t1", "subj_A", on_blob_refs=called.append)
    assert called == [["b_t1"]]
    tenants = {r[0] for r in conn.execute("SELECT tenant_id FROM customer_facts")}
    assert tenants == {"t2"}
    assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1


def test_writer_queue_rolls_back_and_refuses_after_close(db: Database) -> None:
    def failing(conn: sqlite3.Connection) -> None:
        insert_ledger_step(
            conn,
            tenant_id="t1",
            idempotency_key="k",
            step_index=0,
            payload_hash="h",
            correlation_id="c",
        )
        raise ValueError("boom")

    writer = WriterQueue(db)
    with pytest.raises(ValueError):
        writer.submit(failing).result(5)
    assert db.connect().execute("SELECT COUNT(*) FROM execution_ledger").fetchone()[0] == 0
    writer.close()
    with pytest.raises(RuntimeError):
        writer.submit(lambda _c: None)


def test_writer_queue_fails_futures_when_it_cannot_connect(tmp_path: Path) -> None:
    broken = Database(tmp_path / "missing" / "dir" / "x.db")
    writer = WriterQueue(broken)
    writer._thread.join(5)
    with pytest.raises(RuntimeError):
        writer.submit(lambda _c: None)


def test_parallel_init_of_a_fresh_file(tmp_path: Path) -> None:
    errors: list[BaseException] = []

    def start() -> None:
        try:
            init_db(tmp_path / "p.db", fs_type_detector=LOCAL_FS)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=start) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors


def test_unc_paths_count_as_network_shares() -> None:
    assert detect_fs_type(Path("//server/share/saf.db")) == "smbfs"
