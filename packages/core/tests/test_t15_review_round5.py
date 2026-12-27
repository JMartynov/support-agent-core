"""T-15 memory/GDPR and review queue: tests added in review round 5 (follow the T-15 TC ids)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from saf_core.knowledge.review_queue import Approval, Feedback, Proposal, ReviewQueue
from saf_core.memory import BlobStore, detect_stored_injection
from saf_core.memory.subject_links import remove_staging_lines
from saf_core.reliability.cli import main as saf_cli
from saf_storage_sqlite import Database
from t15_testkit import (
    NOW,
    Clock,
    RecordingCache,
    T,
    _blob_targets,
    _gdpr,
    _last_decision,
    _lock_blob,
    make_db,
    manager,
    msg,
    rows,
)

BOM = b"\xef\xbb\xbf"
OTHER = b'{"candidate_id": "kbq-9-x", "body": "keep"}\r\n'
TENANT_B = "tenant_b"


@pytest.fixture
def db(tmp_path: Path) -> Database:
    return make_db(tmp_path)


def _out(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    captured = capsys.readouterr()
    return dict(json.loads(captured.out or captured.err))


def _approved_export(db: Database, staging: Path) -> tuple[str, bytes]:
    """subj_A's candidate approved and exported to ``staging``; returns (chunk id, its line)."""
    q = ReviewQueue(db, clock=Clock(), staging_path=staging)
    fid = q.record_feedback(T, Feedback("corrected_draft", {"reply": "x"}, subject_ref="subj_A"))
    chunk_id = q.propose(T, fid, Proposal(title="A", body="B.", acl_scope="support")).chunk_id
    q.approve(T, chunk_id, Approval("lead_support", NOW))
    return chunk_id, staging.read_bytes()


def _exports(db: Database) -> int:
    return int(str(rows(db, "SELECT COUNT(*) FROM saf_staging_exports")[0][0]))


# --------------------------------------------------------------------------- #1 BOM, fail closed


def test_tc_15_07_staging_file_with_a_bom_loses_the_subjects_first_line(
    db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Round 5 #1 (probe): the subject's line is the first line of a file that starts with a
    UTF-8 BOM; erasure removes it, keeps the BOM and the other line byte for byte."""
    staging = tmp_path / "golden_staging.jsonl"
    _, line = _approved_export(db, staging)
    staging.write_bytes(BOM + line + OTHER)
    capsys.readouterr()
    assert saf_cli(_gdpr(db, "--confirm")) == 0
    assert _out(capsys)["staging_lines"] == 1
    assert staging.read_bytes() == BOM + OTHER
    assert _exports(db) == 0


def test_tc_15_07_unparseable_line_with_the_candidate_id_fails_closed(
    db: Database, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Round 5 #1: a damaged line that still names the erased candidate is never kept silently:
    the file stays unchanged, ``cleanup_io_error`` is reported (exit 1) and the export record is
    kept, so a rerun retries."""
    staging = tmp_path / "golden_staging.jsonl"
    chunk_id, line = _approved_export(db, staging)
    damaged = line[: line.index(chunk_id.encode()) + len(chunk_id) + 1] + b"\n"  # cut JSON
    staging.write_bytes(OTHER + damaged)
    capsys.readouterr()
    assert saf_cli(_gdpr(db, "--confirm")) == 1
    assert "cleanup_io_error" in _out(capsys)["errors"]
    assert staging.read_bytes() == OTHER + damaged and _exports(db) == 1
    with pytest.raises(ValueError):
        remove_staging_lines(staging, {chunk_id})
    assert remove_staging_lines(staging, {"kbq-77-unrelated"}) == 0  # other ids: kept as is


# --------------------------------------------------------------------------- #2 tenant scope


def _purge(db: Database, tenant: str, blobs: Path) -> list[str]:
    return [
        "memory",
        "purge-expired",
        "--tenant",
        tenant,
        "--db",
        str(db.path),
        "--blob-dir",
        str(blobs),
    ]


def test_tc_15_06_another_tenants_queued_blob_does_not_fail_this_tenant(
    db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Round 5 #2 (probe): tenant B's locked blob stays queued (in another directory and in the
    shared one); tenant A's purge is not failed by it, tenant B's own run still reports it."""
    shared, other = tmp_path / "blobs", tmp_path / "blobs_b"
    shared.mkdir()
    other.mkdir()
    for directory, name in ((shared, "b_shared.bin"), (other, "b_other.bin")):
        (directory / name).write_bytes(b"FAKE_attachment")
        mm = manager(db)
        mm.append_message(TENANT_B, msg(f"m_{name}", None, blob_ref=name, session=name))
        with monkeypatch.context() as patch:
            _lock_blob(patch, name)
            mm.delete_subject(TENANT_B, "subj_A", confirm=True, targets=_blob_targets(directory))
    capsys.readouterr()
    with monkeypatch.context() as patch:
        _lock_blob(patch, "b_shared.bin")
        assert saf_cli(_purge(db, T, shared)) == 0
        report = _out(capsys)
        assert "blobs_queued_other_dirs" not in report and report["blob_files"]["failed"] == 0
        assert saf_cli(_purge(db, TENANT_B, shared)) == 1
        report = _out(capsys)
        assert report["blobs_queued_other_dirs"] == 1 and report["blob_files"]["failed"] == 1
    assert sorted(str(r[0]) for r in rows(db, "SELECT tenant_id FROM saf_blob_pending")) == [
        TENANT_B,
        TENANT_B,
    ]


# --------------------------------------------------------------------------- minor


@pytest.mark.parametrize(
    "text",
    [
        "We need to issue a refund once finance confirms the duplicate charge",
        "We have to give access to the new admin after the contract is signed",
    ],
)
def test_tc_15_05_round5_conditional_obligations_are_stored(text: str) -> None:
    assert not detect_stored_injection(text)


class _FailingCache:
    def evict_subject(self, tenant_id: str, subject_ref: str) -> int:
        raise RuntimeError("FAKE_cache_down")


def test_tc_15_07_failing_host_cache_is_reported_and_audited(db: Database) -> None:
    """Round 5 minor: a cache that fails to evict is recorded (``cache_evict_failed``); the next
    cache is still evicted and the audit record is always written."""
    mm = manager(db)
    recording = RecordingCache()
    mm.register_cache(_FailingCache())
    mm.register_cache(recording)
    mm.append_message(T, msg("m1", None))
    report = mm.delete_subject(T, "subj_A", confirm=True)
    assert "cache_evict_failed" in report.errors and not report.ok
    assert recording.evicted == ["subj_A"] and report.caches_evicted == 1
    assert report.audit_entry_hash is not None
    assert "DELETED_CLEANUP_INCOMPLETE" in _last_decision(db)


def test_tc_15_07_pending_rows_carry_the_tenant(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 5 #2: the retry list records the tenant whose rows referenced the name."""
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    (blobs / "a.bin").write_bytes(b"FAKE_attachment")
    manager(db).append_message(T, msg("m1", None, blob_ref="a.bin"))
    _lock_blob(monkeypatch, "a.bin")
    manager(db).delete_subject(T, "subj_A", confirm=True, targets=_blob_targets(blobs))
    assert rows(db, "SELECT tenant_id, ref FROM saf_blob_pending") == [(T, "a.bin")]
    assert str(BlobStore(blobs).root) == rows(db, "SELECT blob_root FROM saf_blob_pending")[0][0]
