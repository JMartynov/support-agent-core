"""A person releases exactly one picture; everything else stays closed. Made-up
pictures only."""

from __future__ import annotations

import ast
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from h07_testkit import START, reply_ticket, run
from saf_adapter_sdk import AdapterConfigError
from saf_adapter_sdk.fake_replies import FakeReplyAdapter
from saf_core import AuthContext, SafConfig
from saf_core.picture_release import (
    PictureReleaseConfig,
    ReleaseStore,
    cli,
    load_picture_release_config,
)
from saf_core.picture_release import config as release_config
from saf_core.picture_release.desk import DECISION_TYPE, ReleaseDesk
from saf_core.reliability.audit_trail import AuditTrailWriter
from saf_core.replies.approvers import PersonApprover
from saf_core.replies.cli import Console
from saf_core.replies.models import ReplyRefused
from saf_core.replies.rights import ALL_RIGHTS
from saf_core.replies.screen import MIN_COLUMNS
from saf_storage_sqlite import init_db
from saf_testkit import made_up_pictures as made_up

TENANT = "tenant_test"
NAME = "Jane Doe desktop.png"
PASSPHRASE = "FAKE passphrase of a person"  # noqa: S105 - test value
FILES = {"f1": made_up.png(), "f2": made_up.jpeg(), "f3": b"INFO started"}


def ticket(**extra: Any) -> dict[str, Any]:
    names = {"f1": NAME, "f2": "error.txt", "f3": "client.png"}
    files = [
        {"attachment_id": i, "filename": n, "mime": "image/png", "size_bytes": 0}
        for i, n in names.items()
    ]
    return reply_ticket(attachments=files, number="4711", **extra)


class Bench:
    """One installation: ``saf.yaml``, the fake helpdesk and a person at the terminal."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch, **section: Any) -> None:
        self.root, self.now = root, START
        self.adapter = FakeReplyAdapter(tickets=[ticket()], test_recipients=["contact_a"])
        self.adapter.attachment_files = dict(FILES)
        self.section = {"enabled": True, **section}
        self.path = root / "saf.yaml"
        mcp = {"tenant_id": TENANT, "acl_scopes": ["l1"], "database": "core.db"}
        config = {"adapter": {"plugin": "fake"}, "mcp": mcp, "picture_release": self.section}
        self.path.write_text(yaml.safe_dump(config), encoding="utf-8")
        self.screen: list[str] = []
        self.answers = ["o", "y"]
        self.opened: list[tuple[str, bytes]] = []
        self.interactive = True
        monkeypatch.setattr(cli, "load_configured_adapter", lambda _: self.adapter)
        monkeypatch.setattr(cli, "utc_clock", lambda: self.now)

    def _open(self, path: Path) -> None:
        self.opened.append((path.suffix, path.read_bytes()))

    def run(self, *argv: str, passphrase: str = PASSPHRASE) -> int:
        answers = iter(self.answers)
        console = Console(
            interactive=lambda: self.interactive,
            passphrase=lambda _: passphrase,
            write=lambda text: self.screen.extend(text.split("\n")),
            ask=lambda _: next(answers, ""),
            columns=lambda: MIN_COLUMNS,
        )
        return cli.main(["picture", *argv, "--config", str(self.path)], console, self._open)

    def release(self, file: str = "f1", **given: Any) -> int:
        who = ("--approver", "staff_1")
        return self.run("release", "--ticket", "t1", "--file", file, *who, **given)

    def live(self, file: str = "f1") -> Any:
        return self.store.live(TENANT, "t1", file, self.now)

    @property
    def store(self) -> ReleaseStore:
        return ReleaseStore(self.root / "saf_pictures.sqlite")

    def audit(self) -> AuditTrailWriter:
        return AuditTrailWriter(init_db(self.root / "core.db"))


@pytest.fixture
def b(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Bench:
    bench = Bench(tmp_path, monkeypatch)
    assert bench.run("register", "--approver", "staff_1") == 0
    bench.screen.clear()
    return bench


def refusal(capsys: pytest.CaptureFixture[str]) -> list[str]:
    return list(json.loads(capsys.readouterr().err)["refused"])


def test_a_person_sees_the_picture_and_releases_exactly_this_one(b: Bench) -> None:
    assert b.release() == 0
    screen = "\n".join(b.screen)
    for shown in ("4711", NAME, "PNG, 4 x 3 pixels", f"{len(FILES['f1'])} bytes", "TEST (test"):
        assert shown in screen
    release = b.live()
    assert release.sha256 in screen and release.approver_id == "staff_1"
    [(suffix, seen)] = b.opened
    assert suffix == ".png" and seen.startswith(b"\x89PNG") and made_up.HIDDEN not in seen
    assert b.live("f2") is None
    assert not list(b.root.glob("*_view"))  # the copy is gone


def test_the_release_ends_by_time_and_can_be_withdrawn(b: Bench) -> None:
    assert b.release() == 0
    release = b.live()
    b.now += timedelta(minutes=15)
    assert b.live() is None
    b.now -= timedelta(minutes=10)
    assert b.run("withdraw", "--release-id", release.release_id) == 0
    assert b.live() is None
    b.screen.clear()
    assert b.run("list", "--ticket", "t1") == 0
    [listed] = json.loads("\n".join(b.screen))
    assert listed["state"] == "WITHDRAWN" and NAME not in str(listed)


def test_the_audit_chain_holds_ids_and_the_hash_only(b: Bench) -> None:
    assert b.release() == 0
    release = b.live()
    assert b.run("withdraw", "--release-id", release.release_id) == 0
    audit = b.audit()
    records = [r for r in audit.records_of(TENANT, "t1") if r["decision_type"] == DECISION_TYPE]
    assert [r["action"] for r in records] == ["released", "withdrawn"]
    assert records[0]["content_hash"] == release.sha256 and records[0]["approved_by"] == "staff_1"
    assert audit.verify_chain(TENANT).ok
    stored = b"".join(p.read_bytes() for p in b.root.iterdir() if p.is_file())
    assert b"Jane" not in stored and made_up.HIDDEN not in stored


@pytest.mark.parametrize("said", [[], ["q"], ["y"], ["o", "yes please"], ["o", ""]])
def test_without_a_look_nothing_is_released(
    b: Bench, said: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    b.answers = said
    assert b.release() == 1 and refusal(capsys) == ["not_released"]
    assert b.live() is None and not list(b.root.glob("*_view"))


def test_without_a_viewer_the_person_opens_the_file(
    b: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def none(_: Path) -> None:
        raise OSError

    monkeypatch.setattr(b, "_open", none)
    assert b.release() == 0
    assert "No program opened it. Open the file above yourself." in b.screen


@pytest.mark.parametrize("stop", [EOFError, KeyboardInterrupt])
def test_no_answer_ends_it_and_removes_the_copy(
    b: Bench, stop: type[BaseException], capsys: pytest.CaptureFixture[str]
) -> None:
    def gone(_: str) -> str:
        raise stop

    console = Console(
        interactive=lambda: True, write=lambda _: None, ask=gone, columns=lambda: MIN_COLUMNS
    )
    command = ["picture", "release", "--ticket", "t1", "--file", "f1", "--approver", "staff_1"]
    assert cli.main([*command, "--config", str(b.path)], console, b._open) == 1
    assert refusal(capsys) == ["stopped_without_an_answer"]
    assert b.live() is None and not list(b.root.glob("*_view"))


def test_a_locked_database_is_told_and_can_still_be_read(
    b: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    store = b.store
    with closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        assert store.of_tenant(TENANT) == []
        assert b.run("list") == 2
    assert "locked" in json.loads(capsys.readouterr().err)["error"]


@pytest.mark.parametrize("command", [["list"], ["withdraw", "--release-id", "x"]])
def test_every_command_removes_what_is_old(b: Bench, command: list[str]) -> None:
    assert b.release() == 0
    folder = b.root / "saf_pictures_view"
    folder.mkdir()
    for name, age in (("picture_old.png", 3600), ("picture_new.png", 0)):
        (folder / name).write_bytes(b"x")
        os.utime(folder / name, (time.time() - age,) * 2)
    b.now += timedelta(days=31)
    b.run(*command)
    assert b.store.of_tenant(TENANT) == []
    assert [p.name for p in folder.iterdir()] == ["picture_new.png"]


def test_the_person_is_warned_about_transparent_parts(b: Bench) -> None:
    assert b.release() == 0 and "WARNING" not in "\n".join(b.screen)
    see_through = made_up.png(4, 3, made_up.png_chunk(b"tRNS", b"\0\0"))
    b.adapter.attachment_files = {"f1": see_through}
    assert b.release() == 0 and "transparent" in "\n".join(b.screen)


def test_only_a_person_with_the_passphrase(b: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    assert b.release(passphrase="FAKE another passphrase") == 1  # noqa: S106 - test value
    assert refusal(capsys) == ["approver_not_authenticated"]
    b.interactive = False
    assert b.release() == 1 and refusal(capsys) == ["needs_an_interactive_terminal"]
    assert b.run("test-release", "--ticket", "t1", "--file", "f1") == 1
    assert refusal(capsys) == ["scripted_release_off"]
    assert b.live() is None


def test_the_content_decides_and_not_the_name(b: Bench, capsys: pytest.CaptureFixture[str]) -> None:
    assert b.release("f2") == 0 and b.live("f2")  # a JPEG that is called error.txt
    assert b.release("f3") == 1 and refusal(capsys) == ["not_a_picture"]
    assert b.release("f9") == 1 and refusal(capsys) == ["file_not_in_this_ticket"]


def test_a_real_customer_is_refused_before_anything_is_loaded(
    b: Bench, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(b.adapter, "download_attachment_stream", None)
    b.adapter.test_recipients = set()
    assert b.release() == 1 and refusal(capsys) == ["not_a_test_target"]
    b.adapter.test_recipients, b.adapter.test_system = {"contact_a"}, False
    assert b.release() == 1 and refusal(capsys) == ["not_a_test_target"]
    assert b.live() is None


def test_a_ticket_outside_the_scopes_is_refused(
    b: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    b.adapter._tickets["t1"].raw["acl_scope"] = "other"
    assert b.release() == 1 and refusal(capsys) == ["acl_scope_denied"]


def test_the_person_must_decide_in_time(b: Bench) -> None:
    auth = AuthContext(tenant_id=TENANT, acl_scopes=("l1",))
    config = PictureReleaseConfig(enabled=True)
    desk = ReleaseDesk(b.adapter, auth, config, b.store, b.audit(), lambda: b.now)
    look = run(desk.look("t1", "f1"))
    b.now += timedelta(minutes=16)
    with pytest.raises(ReplyRefused, match="review_expired"):
        desk.release(look, PersonApprover("staff_1", b"a" * 32, rights=ALL_RIGHTS))


def test_the_script_of_a_test_run_needs_its_own_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    b = Bench(tmp_path, monkeypatch, scripted_release=True)
    assert b.run("test-release", "--ticket", "t1", "--file", "f1") == 0
    assert b.live().approver_id == "scripted-test-approver"
    b.adapter.test_system = False
    assert b.run("test-release", "--ticket", "t1", "--file", "f2") == 1
    assert refusal(capsys) == ["not_a_test_target"]


# ------------------------------------------------------------------ the block for real customers


def load(**section: Any) -> PictureReleaseConfig:
    return load_picture_release_config(SafConfig.model_validate({"picture_release": section}))


def test_off_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert load_picture_release_config(SafConfig.model_validate({})).enabled is False
    b = Bench(tmp_path, monkeypatch, enabled=False)
    assert b.release() == 1 and refusal(capsys) == ["picture_release_not_configured"]


def test_no_setting_opens_pictures_of_real_customers(b: Bench) -> None:
    with pytest.raises(AdapterConfigError, match="privacy check"):
        load(enabled=True, test_targets_only=False)
    with pytest.raises(AdapterConfigError, match="invalid picture_release: release_ttl_sec"):
        load(release_ttl_sec=1)
    unchecked = PictureReleaseConfig(enabled=True).model_copy(update={"test_targets_only": False})
    b.adapter.test_system = False
    auth = AuthContext(tenant_id=TENANT, acl_scopes=("l1",))
    desk = ReleaseDesk(b.adapter, auth, unchecked, b.store, b.audit(), lambda: b.now)
    with pytest.raises(ReplyRefused, match="not_a_test_target"):
        run(desk.look("t1", "f1"))


def test_the_block_is_a_constant_in_the_code() -> None:
    tree = ast.parse(Path(release_config.__file__).read_text(encoding="utf-8"))
    values = [
        node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "LIVE_PICTURES_APPROVED"
        and isinstance(node.value, ast.Constant)
    ]
    assert values == [False]
