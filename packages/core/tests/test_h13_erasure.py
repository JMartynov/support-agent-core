"""H-13: ``gdpr delete-subject`` and downloaded attachments."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from h13_testkit import chunks
from saf_core.attachments import AttachmentStore, FileRef
from saf_core.attachments.erasure import FILES_LEFT
from saf_core.memory.cli import main
from saf_storage_sqlite import init_db
from t15_testkit import erasure_copy


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    db = init_db(tmp_path / "agent.db")
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO case_summaries (tenant_id, summary_id, subject_ref, ticket_id, summary, "
            "created_at) VALUES ('t', 's1', 'subj_a', 'k1', 'x', '2026-01-01T00:00:00Z')"
        )
    store = AttachmentStore(tmp_path / "saf_attachments")
    for tenant, ticket in (("t", "k1"), ("t", "k2"), ("u", "k1")):
        asyncio.run(store.save(FileRef(tenant, ticket, "f"), chunks(b"INFO")))
    return tmp_path


def run(folder: Path, *extra: str, subject: str = "subj_a") -> int:
    who = ["--tenant", "t", "--subject", subject, "--db", str(folder / "agent.db")]
    copy = erasure_copy(folder / "agent.db")
    return main(["gdpr", "delete-subject", *who, *copy, *extra])


def test_the_files_of_the_known_tickets_are_deleted(
    folder: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = ["--attachments-dir", str(folder / "saf_attachments")]
    store = AttachmentStore(folder / "saf_attachments")
    assert run(folder, *files) == 0
    assert json.loads(capsys.readouterr().out)["attachment_files"] == 1
    assert store.count_all() == 3  # a dry run
    assert run(folder, *files, "--confirm") == 0
    body = json.loads(capsys.readouterr().out)
    assert body["attachment_files"] == 1 and body["warnings"] == [FILES_LEFT]
    assert store.count("t", "k1") == 0 and store.count_all() == 2


def test_it_warns_when_no_ticket_is_known(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    files = ["--attachments-dir", str(folder / "saf_attachments")]
    assert run(folder, *files, "--confirm", subject="subj_b") == 0
    body = json.loads(capsys.readouterr().out)
    assert body["attachment_files"] == 0 and body["warnings"] == [FILES_LEFT]


def test_the_folder_cannot_be_forgotten(folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(folder, "--confirm") == 2
    assert "--attachments-dir" in capsys.readouterr().err
    assert run(folder, "--attachments-dir", str(folder / "missing")) == 2


def test_files_that_stay_make_the_run_incomplete(
    folder: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AttachmentStore, "delete_ticket", lambda *_: 0)
    assert run(folder, "--attachments-dir", str(folder / "saf_attachments"), "--confirm") == 1
    assert json.loads(capsys.readouterr().out)["errors"] == ["attachments:failed"]
