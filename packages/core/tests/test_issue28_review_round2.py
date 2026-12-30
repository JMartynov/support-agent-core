"""A confirmation that was not stored, or belongs to another file, locks nobody out."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from saf_core.config import load_config
from saf_core.picture_release.desk import ScriptedReleaser
from saf_core.replies import approvers
from saf_core.replies.approvers import ApproverFile
from saf_core.replies.console import identity
from saf_core.replies.models import ReplyRefused
from test_h07_cli import Install, Terminal
from test_h07_guards import refused
from test_issue28_approver_limits import PASS, edit, quick, version_1
from test_issue28_commands import install, records, refusal
from test_issue28_review_round1 import approvers_of, picture

__all__ = ["install", "quick"]
DORA = ("--approver", "staff_dora")
CONFIRM = ("confirm-rights", *DORA, "--may", "all")


@pytest.fixture
def updated(install: Install) -> Install:
    """After an update: a file of version 1, and nothing recorded about its rights."""
    version_1(approvers_of(install).path, "staff_dora")
    return install


def confirm(install: Install) -> tuple[int, str]:
    terminal = Terminal(PASS)
    return install.reply(terminal, *CONFIRM), terminal.text


def failing_save(patch: pytest.MonkeyPatch, error: BaseException) -> None:
    def fails(_self: Path, _target: Path) -> None:
        raise error

    patch.setattr(Path, "replace", fails)


def test_a_failed_save_can_be_repeated(
    updated: Install, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before = approvers_of(updated).path.read_bytes()
    for _ in range(2):
        with monkeypatch.context() as patch:
            failing_save(patch, PermissionError("FAKE open in another program"))
            assert confirm(updated)[0] == 1
        assert refusal(capsys) == ["approver_file_not_writable"]
    assert approvers_of(updated).path.read_bytes() == before
    assert records(updated)[-1]["action"] == "approver_change_not_stored"
    assert confirm(updated)[0] == 0
    # now it is stored: deleted rights are not confirmed again
    edit(approvers_of(updated), lambda data: data["staff_dora"].pop("rights"))
    assert confirm(updated)[0] == 1 and refusal(capsys) == ["approver_had_rights_before"]


def test_a_file_that_cannot_be_read_again_can_be_repeated(
    updated: Install, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fails(*_: object) -> None:
        raise ReplyRefused("approver_file_unreadable")

    with monkeypatch.context() as patch:
        patch.setattr(ApproverFile, "_save", fails)
        assert confirm(updated)[0] == 1
    assert refusal(capsys) == ["approver_file_unreadable"]
    assert confirm(updated)[0] == 0


def test_the_same_key_in_capital_letters_is_the_same_entry(
    updated: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    assert confirm(updated)[0] == 0

    def changed(data: dict[str, Any]) -> None:
        entry = data["staff_dora"]
        del entry["rights"]
        entry["salt"] = entry["salt"].upper()

    edit(approvers_of(updated), changed)
    assert confirm(updated)[0] == 1 and refusal(capsys) == ["approver_had_rights_before"]


def test_a_failed_change_does_not_hide_the_rights_from_before(
    install: Install, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    version_1(approvers_of(install).path, "staff_dora")
    assert confirm(install)[0] == 0
    with monkeypatch.context() as patch:
        failing_save(patch, PermissionError("FAKE"))
        rights = ("rights", *DORA, "--by", "staff_dora", "--may", "all")
        assert install.reply(Terminal(PASS, PASS), *rights) == 1
    assert refusal(capsys) == ["approver_file_not_writable"]
    edit(approvers_of(install), lambda data: data["staff_dora"].pop("rights"))
    assert confirm(install)[0] == 1 and refusal(capsys) == ["approver_had_rights_before"]


def test_a_process_that_ends_in_between_has_a_way_out(
    updated: Install, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with monkeypatch.context() as patch:
        failing_save(patch, KeyboardInterrupt())
        with pytest.raises(KeyboardInterrupt):
            confirm(updated)
    code, text = confirm(updated)
    assert code == 1 and refusal(capsys) == ["approver_had_rights_before"]
    assert "move the approver file away" in text
    path = approvers_of(updated).path
    path.replace(path.with_suffix(".old"))
    assert updated.reply(Terminal(PASS, PASS), "register", *DORA) == 0


def test_the_same_person_in_another_file_does_not_count(updated: Install) -> None:
    """Replies and articles can have their own files. Another registration has another key."""
    file = approvers_of(updated)
    assert confirm(updated)[0] == 0
    version_1(file.path, "staff_dora")
    other_salt = bytes(range(1, 17))
    check = approvers._derive(PASS, other_salt, "n=131072,r=8,p=1")[1]
    edit(file, lambda data: data["staff_dora"].update(salt=other_salt.hex(), check=check))
    assert confirm(updated)[0] == 0


@pytest.mark.parametrize("which", ["old", "new"])
def test_a_renewed_key_is_still_the_same_entry(
    updated: Install, which: str, capsys: pytest.CaptureFixture[str]
) -> None:
    file, salt = approvers_of(updated), bytes(range(16))
    check = approvers._derive(PASS, salt, approvers._OLD_COST)[1]
    edit(file, lambda data: data["staff_dora"].update(scrypt=approvers._OLD_COST, check=check))
    old = json.loads(file.path.read_text("utf-8"))
    assert confirm(updated)[0] == 0
    who = ("rights", *DORA, "--by", "staff_dora", "--may", "all")
    assert updated.reply(Terminal(PASS, PASS), *who) == 0  # renews the key
    if which == "old":
        file.path.write_text(json.dumps(old), encoding="utf-8")
    else:
        edit(file, lambda data: data["staff_dora"].pop("rights"))
        assert json.loads(file.path.read_text("utf-8"))["staff_dora"]["salt"] != salt.hex()
    assert confirm(updated)[0] == 1 and refusal(capsys) == ["approver_had_rights_before"]


def with_database(install: Install, name: str) -> Path:
    config = yaml.safe_load(install.path.read_text("utf-8"))
    config["mcp"]["database"] = name
    install.path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return identity(load_config(install.path))[1]


def test_a_missing_database_is_not_created_by_a_confirmation(
    updated: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = with_database(updated, "elsewhere.sqlite")
    code, text = confirm(updated)
    assert code == 1 and refusal(capsys) == ["audit_trail_not_found"]
    assert "mcp.database" in text and not missing.exists()
    assert approvers_of(updated).stated() == {"staff_dora": None}


def test_a_database_that_cannot_be_used_has_its_own_reason(
    updated: Install, capsys: pytest.CaptureFixture[str]
) -> None:
    damaged = with_database(updated, "damaged.sqlite")
    damaged.write_bytes(b"FAKE no database " * 100)
    assert confirm(updated)[0] == 1 and refusal(capsys) == ["audit_trail_not_available"]
    with_database(updated, "no_folder/saf.sqlite")
    approvers_of(updated).path.unlink()
    assert updated.reply(Terminal(PASS, PASS), "register", *DORA) == 1
    assert refusal(capsys) == ["audit_trail_not_available"]
    assert approvers_of(updated).is_empty()


def test_only_the_script_itself_releases_without_the_file(tmp_path: Path) -> None:
    class Claims(ScriptedReleaser):
        approver_id = "staff_zoe"
        scripted = False

    desk, look = picture(tmp_path)
    assert refused(desk.release, look, Claims()) == ("approver_not_registered",)
