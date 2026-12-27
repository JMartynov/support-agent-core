"""Issue #127: what a newer program wrote is kept or refused, never ignored and never lost."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ReplyBench
from saf_core.replies.approvers import ApproverFile
from test_approver_cost import PASS, STRONG, old_file
from test_issue73_doubts import refused

SCOPE = {"queues": ["billing"], "live": False}


@pytest.fixture
def bench(tmp_path: Path) -> ReplyBench:
    return ReplyBench(tmp_path)


def _change(file: ApproverFile, head: dict[str, Any], entry: dict[str, Any]) -> None:
    data = json.loads(file.path.read_text("utf-8"))
    data["staff_a"].update(entry)
    file.path.write_text(json.dumps({**head, **data}), encoding="utf-8")


def _data(file: ApproverFile) -> dict[str, Any]:
    return dict(json.loads(file.path.read_text("utf-8")))


def test_unknown_keys_survive_a_registration_and_a_renewal(tmp_path: Path) -> None:
    file = old_file(tmp_path)
    _change(file, {"$version": 1, "$note": ["kept"]}, {"scope": SCOPE})
    alice = file.unlock("staff_a", PASS)  # renews the entry, so the file is written
    assert _data(file)["staff_a"]["scrypt"] == STRONG
    file.register("staff_b", PASS, by=alice)
    data = _data(file)
    assert list(data) == ["$version", "$note", "staff_a", "staff_b"]
    assert data["$version"] == 1 and data["$note"] == ["kept"]
    assert data["staff_a"]["scope"] == SCOPE and "scope" not in data["staff_b"]


@pytest.mark.parametrize(
    ("version", "reason"),
    [(2, "approver_file_from_newer_version")]
    + [(wrong, "approver_file_unreadable") for wrong in (0, True, "2", None, 1.0)],
)
def test_another_version_is_refused_and_the_file_stays(
    tmp_path: Path, version: object, reason: str
) -> None:
    file = old_file(tmp_path)
    alice = file.unlock("staff_a", PASS)
    _change(file, {"$version": version}, {})
    before = file.path.read_bytes()
    assert refused(file.unlock, "staff_a", PASS) == (reason,)
    assert refused(file.register, "staff_b", PASS, alice) == (reason,)
    assert refused(file.is_empty) == (reason,)
    assert file.path.read_bytes() == before


def test_a_newer_file_is_named_as_such_even_if_its_entries_look_different(tmp_path: Path) -> None:
    path = tmp_path / "approvers.json"
    path.write_text(json.dumps({"$version": 2, "approvers": ["other form"]}), encoding="utf-8")
    assert refused(ApproverFile(path).is_empty) == ("approver_file_from_newer_version",)


def test_an_approval_with_an_unknown_field_is_not_sent(bench: ReplyBench) -> None:
    approval = bench.approve(bench.prepare())
    bench.sql("ALTER TABLE reply_approvals ADD COLUMN only_queue TEXT")
    assert refused(bench.send, approval) == ("approval_from_newer_version",)
    assert bench.sent == []
