"""The passphrase check costs more; old entries keep working."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from saf_core.replies import approvers
from saf_core.replies.approvers import ApproverFile
from saf_core.replies.models import ReplyRefused
from saf_core.replies.rights import ALL_RIGHTS
from saf_core.replies.screen import approver_line

PASS = "FAKE correct horse battery"  # noqa: S105 - test value
STRONG = "n=131072,r=8,p=1"


def old_file(root: Path) -> ApproverFile:
    """A confirmed entry with the cost from before: no cost settings, N = 2**15."""
    salt = bytes(range(16))
    key, check = approvers._derive(PASS, salt, "n=32768,r=8,p=1")
    entry: dict[str, Any] = {"salt": salt.hex(), "check": check, "registered_by": "first_approver"}
    entry["registered_at"] = "2026-01-01T00:00:00+00:00"
    entry["rights"] = {"may": sorted(ALL_RIGHTS), "by": "staff_a", "at": entry["registered_at"]}
    entry = approvers._sealed("staff_a", entry, partial(approvers._mac, key))
    path = root / "approvers.json"
    path.write_text(json.dumps({"$version": 2, "staff_a": entry}), encoding="utf-8")
    return ApproverFile(path)


def names(file: ApproverFile) -> set[str]:
    return set(json.loads(file.path.read_text("utf-8"))) - {"$version"}


def stored(file: ApproverFile) -> dict[str, Any]:
    return dict(json.loads(file.path.read_text("utf-8"))["staff_a"])


def test_a_new_entry_has_the_strong_cost(tmp_path: Path) -> None:
    file = ApproverFile(tmp_path / "approvers.json")
    file.register("staff_a", PASS)
    assert stored(file)["scrypt"] == STRONG
    assert file.unlock("staff_a", PASS).renewed_from == ""


def test_an_old_entry_works_and_is_renewed_once(tmp_path: Path) -> None:
    file = old_file(tmp_path)
    before = stored(file)
    with pytest.raises(ReplyRefused, match="not_authenticated"):
        file.unlock("staff_a", "another passphrase")
    assert stored(file) == before
    first = file.unlock("staff_a", PASS)
    now = stored(file)
    assert now["scrypt"] == STRONG and now["salt"] != before["salt"]
    assert now["registered_at"] == before["registered_at"]
    assert first.renewed_from and first.renewed_from in approver_line(first)
    again = file.unlock("staff_a", PASS)
    assert again.fingerprint == first.fingerprint and again.renewed_from == ""
    assert again.sign(b"x") == first.sign(b"x")


def test_an_old_entry_works_where_the_file_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = old_file(tmp_path)

    def read_only(_: object) -> None:
        raise PermissionError

    monkeypatch.setattr(file, "_save", read_only)
    assert file.unlock("staff_a", PASS).renewed_from == ""


def test_other_cost_settings_are_refused(tmp_path: Path) -> None:
    file = old_file(tmp_path)
    entry = {**stored(file), "scrypt": "n=2,r=8,p=1"}
    file.path.write_text(json.dumps({"$version": 2, "staff_a": entry}), encoding="utf-8")
    with pytest.raises(ReplyRefused, match="unreadable"):
        file.unlock("staff_a", PASS)


@pytest.mark.parametrize("error", [MemoryError, ValueError])
def test_an_old_entry_works_without_the_memory_for_the_new_cost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[Exception]
) -> None:
    file = old_file(tmp_path)
    before, derive = stored(file), approvers._derive

    def small(passphrase: str, salt: bytes, cost: str) -> tuple[bytes, str]:
        if cost == STRONG:
            raise error
        return derive(passphrase, salt, cost)

    monkeypatch.setattr(approvers, "_derive", small)
    assert file.unlock("staff_a", PASS).renewed_from == ""
    assert stored(file) == before


def _meanwhile(
    file: ApproverFile, monkeypatch: pytest.MonkeyPatch, other: Callable[[], None]
) -> threading.Thread:
    """``other`` runs as another process would, between reading and writing the file."""
    save, thread = file._save, threading.Thread(target=other)

    def slow(entries: dict[str, dict[str, str]]) -> None:
        thread.start()
        thread.join(1.5)  # without a lock it is finished by then
        save(entries)

    monkeypatch.setattr(file, "_save", slow)
    return thread


def test_a_renewal_keeps_an_approver_registered_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = old_file(tmp_path)
    # Vouched for by somebody else: the renewal ends the old key of staff_a at once.
    file.register("staff_v", PASS, file.unlock("staff_a", PASS, _refuse), ALL_RIGHTS)
    voucher = file.unlock("staff_v", PASS)
    other = ApproverFile(file.path)
    thread = _meanwhile(file, monkeypatch, lambda: _register(other, "staff_b", voucher))
    assert file.unlock("staff_a", PASS).renewed_from
    thread.join(20)
    assert names(file) == {"staff_a", "staff_b", "staff_v"}
    assert (
        file.rights_of(file.unlock("staff_a", PASS)) == ALL_RIGHTS
    )  # signed again with the new key


def test_two_registrations_at_once_are_both_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = ApproverFile(tmp_path / "approvers.json")
    file.register("staff_a", PASS)
    voucher, other = file.unlock("staff_a", PASS), ApproverFile(file.path)
    thread = _meanwhile(file, monkeypatch, lambda: _register(other, "staff_b", voucher))
    _register(file, "staff_c", voucher)
    thread.join(20)
    assert names(file) == {"staff_a", "staff_b", "staff_c"}


def _refuse(_old: str, _new: str) -> None:
    raise OSError


def _register(file: ApproverFile, name: str, by: approvers.PersonApprover) -> None:
    file.register(name, PASS, by)


def test_without_a_record_nothing_is_renewed(tmp_path: Path) -> None:
    file = old_file(tmp_path)
    before = stored(file)
    assert file.unlock("staff_a", PASS, _refuse).renewed_from == ""
    assert stored(file) == before
