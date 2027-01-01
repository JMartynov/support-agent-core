"""The whole program with an invented helpdesk. The MCP server is replaced: it has tests."""

from __future__ import annotations

import io
import json
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import keyring
import pytest
import yaml
from fake_setup import KEY, VARIABLE, FakeSetup
from keyring.backend import KeyringBackend
from keyring.errors import KeyringLocked, NoKeyringError, PasswordDeleteError
from saf_adapter_sdk.setup import Access, Finding, HelpdeskError
from saf_core.config import load_config, load_core_settings
from saf_setup import cli, dialog, doctor, settings, workspace
from saf_setup import home as home_module
from saf_setup.home import Home
from saf_setup.keys import KeyStore
from saf_setup.probe import ProbeError


class MemoryStore(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()  # type: ignore[no-untyped-call]
        self.kept: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self.kept[service, username] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self.kept.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        if self.kept.pop((service, username), None) is None:
            raise PasswordDeleteError


class NoStore(KeyringBackend):
    priority = 0

    def set_password(self, service: str, username: str, password: str) -> None:
        raise NoKeyringError

    def get_password(self, service: str, username: str) -> str | None:
        raise NoKeyringError

    def delete_password(self, service: str, username: str) -> None:
        raise NoKeyringError


class FakeProbe:
    """Stands for the MCP server that the program starts."""

    read: list[str] = []

    def __init__(self, entry: dict[str, Any]) -> None:
        self.entry = entry

    def __enter__(self) -> FakeProbe:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def tools(self) -> set[str]:
        return {*workspace.NO_QUESTION, "write_note"}

    def read_ticket(self, ticket_id: str) -> None:
        self.read.append(ticket_id)


class EntryPoint:
    def load(self) -> type[FakeSetup]:
        return FakeSetup


@pytest.fixture
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MemoryStore:
    monkeypatch.setenv("SUPPORT_AGENT_HOME", str(tmp_path / "home of FAKE"))
    monkeypatch.setattr(cli, "installed", lambda: {"fake": EntryPoint()})
    monkeypatch.setattr(doctor, "Probe", FakeProbe)
    monkeypatch.setattr(FakeProbe, "read", [])
    store = MemoryStore()
    keyring.set_keyring(store)
    monkeypatch.setattr(workspace, "claude_program", lambda: "claude")
    monkeypatch.setattr(workspace, "is_new_enough", lambda _: True)
    return store


@pytest.fixture(autouse=True)
def keep_keyring() -> Any:
    old = keyring.get_keyring()
    yield
    keyring.set_keyring(old)


def type_in(monkeypatch: pytest.MonkeyPatch, *lines: str) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(f"{line}\n" for line in lines)))


def set_up(monkeypatch: pytest.MonkeyPatch) -> Home:
    type_in(monkeypatch, "", KEY, "2")
    assert cli.main(["setup", "--without-claude"]) == 0
    return Home.of("fake")


def all_text(home: Home) -> str:
    files = [file for file in home.folder.rglob("*") if file.is_file()]
    return "\n".join(file.read_text(encoding="utf-8") for file in files)


def test_setup_connects_everything(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    home = set_up(monkeypatch)

    config = yaml.safe_load(home.config.read_text(encoding="utf-8"))
    assert config["adapter"] == {
        "plugin": "fake",
        "settings": {"url": FakeSetup.good, "desk": "desk-1"},
    }
    assert config["mcp"]["test_ticket_allowlist"] == ["12"]
    assert FakeProbe.read == ["12"]
    [(service, name)] = store.kept
    assert service == "support-agent"
    assert name.startswith("fake-") and name.endswith(f"/{VARIABLE}")
    assert list(store.kept.values()) == [KEY]


def test_the_core_accepts_the_written_settings(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)

    settings = load_core_settings(load_config(home.config))

    assert "gdpr_delete" in settings.policy_rules().stop_topics
    assert settings.sla_rules().waiting_client_statuses == frozenset({"2"})


def test_the_key_is_in_no_file_and_not_on_the_screen(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = set_up(monkeypatch)

    screen = capsys.readouterr()
    assert KEY not in all_text(home) + screen.out + screen.err


def test_the_log_has_steps_but_no_ticket_text_and_no_address(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)

    log = home.log.read_text(encoding="utf-8")
    assert "found: ok helpdesk" in log
    assert "subject" not in log
    assert "example.test" not in log


def test_without_a_password_store_the_key_is_in_a_private_file(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    keyring.set_keyring(NoStore())  # type: ignore[no-untyped-call]

    home = set_up(monkeypatch)

    file = home.folder / "settings" / "keys.json"
    assert json.loads(file.read_text(encoding="utf-8")) == {VARIABLE: KEY}
    if sys.platform != "win32":
        assert file.stat().st_mode & 0o077 == 0
    assert "no password store" in capsys.readouterr().out


def test_an_unusable_address_is_asked_again(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    type_in(monkeypatch, "http://desk.example.test", "", KEY, "1")

    assert cli.main(["setup", "--without-claude"]) == 0
    assert "must start with https://" in capsys.readouterr().out


def test_a_wrong_address_is_repaired_during_the_setup(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    type_in(monkeypatch, "https://other.example.test", KEY, FakeSetup.good, "1")

    assert cli.main(["setup", "--without-claude"]) == 0


def test_a_wrong_key_stores_nothing(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    type_in(monkeypatch, "", "FAKE_wrong", "n")

    assert cli.main(["setup", "--without-claude"]) == 1
    assert store.kept == {}
    assert not Home.of("fake").is_set_up


def test_repairs_end(monkeypatch: pytest.MonkeyPatch, store: MemoryStore) -> None:
    wrong = ["https://other.example.test"] * (doctor.MAX_REPAIRS + 1)
    type_in(monkeypatch, wrong[0], KEY, *wrong[1:], "n")

    assert cli.main(["setup", "--without-claude"]) == 1


def test_ended_input_stops_the_setup(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    type_in(monkeypatch)

    assert cli.main(["setup", "--without-claude"]) == 1
    assert store.kept == {}


@pytest.mark.parametrize(("step", "what"), [("settled", "account"), ("rules", "statuses")])
def test_a_helpdesk_that_stops_answering_stores_nothing(
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    step: str,
    what: str,
) -> None:
    def stops(*_: object) -> None:
        raise HelpdeskError(Finding("problem", "timeout", "FAKE too slow.", "Wait."))

    monkeypatch.setattr(FakeSetup, step, stops)
    type_in(monkeypatch, "", KEY, "2")

    assert cli.main(["setup", "--without-claude"]) == 1

    output = capsys.readouterr()
    assert "FAKE too slow." in output.out
    assert f"the {what} cannot be read; nothing was stored" in output.err
    assert store.kept == {} and not Home.of("fake").is_set_up


def test_a_stopped_setup_does_not_ask_for_rules_that_are_there(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)
    home_module.write_json(home.record, home.read_record() | {"finished": False})
    monkeypatch.setattr(FakeSetup, "rules", lambda *_: pytest.fail("asked again"))
    type_in(monkeypatch, "", KEY, "2")

    assert cli.main(["setup", "--without-claude"]) == 0


def test_rules_of_another_connection_are_named(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = set_up(monkeypatch)
    config = settings.read_config(home)
    config["adapter"]["settings"]["desk"] = "desk-0"
    settings.write_settings(home, config, {})
    type_in(monkeypatch, "y", "1")

    assert cli.main(["setup", "--without-claude"]) == 0

    assert "may come from another account" in capsys.readouterr().out
    assert settings.read_config(home)["adapter"]["settings"]["desk"] == "desk-1"


def test_a_lost_setting_is_found(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """For example the number of the test account, which keeps real customers out."""
    home = set_up(monkeypatch)
    config = settings.read_config(home)
    del config["adapter"]["settings"]["desk"]
    settings.write_settings(home, config, {})

    assert cli.main(["doctor"]) == 1
    assert "lacks a setting that the setup wrote: desk" in capsys.readouterr().out


@pytest.mark.parametrize("shows_again", [False, True])
def test_a_refused_key_is_stored_only_if_it_was_shown_once(
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    shows_again: bool,
) -> None:
    set_up(monkeypatch)
    [entry] = store.kept
    store.kept[entry] = "FAKE_old"

    class Desk(FakeSetup):
        shows_keys_again = shows_again

        def examine(self, access: Access) -> list[Finding]:
            code = access.keys[VARIABLE]
            return [Finding("problem", "wrong_key", code, "Next.", repairable=code == "FAKE_old")]

        def repair(self, dialog: Any, access: Access, code: str) -> Access | None:
            return replace(access, keys={VARIABLE: "FAKE_refused"})

    monkeypatch.setattr(EntryPoint, "load", lambda _: Desk)

    assert cli.main(["doctor", "--fix"]) == 1
    assert store.kept[entry] == ("FAKE_old" if shows_again else "FAKE_refused")
    assert ("new key was not stored" in capsys.readouterr().out) is shows_again


def test_with_two_helpdesks_each_command_names_the_one(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "installed", lambda: {"fake": EntryPoint(), "other": EntryPoint()})
    assert cli.main(["doctor"]) == 1
    assert "Installed: fake, other" in capsys.readouterr().err

    type_in(monkeypatch, "", KEY, "2")
    assert cli.main(["setup", "--without-claude", "--helpdesk", "fake"]) == 0

    assert "support-agent start --helpdesk fake" in capsys.readouterr().out


def test_a_second_setup_does_not_ask_for_the_rules_again(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)
    before = home.read_record()["rules"]
    monkeypatch.setattr(FakeSetup, "rules", lambda *_: pytest.fail("asked again"))
    type_in(monkeypatch, "y", "1")

    assert cli.main(["setup", "--without-claude"]) == 0

    assert home.read_record()["rules"] == before


def test_a_second_setup_keeps_connection_rules_and_switch(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)
    home.switch.write_text("default:\n  ai_enabled: false\n", encoding="utf-8")
    policy = home.policy.read_text(encoding="utf-8") + "# mine\n"
    home.policy.write_text(policy, encoding="utf-8")
    type_in(monkeypatch, "y", "1")

    assert cli.main(["setup", "--without-claude"]) == 0

    assert "ai_enabled: false" in home.switch.read_text(encoding="utf-8")
    assert home.policy.read_text(encoding="utf-8") == policy


@pytest.mark.parametrize(
    "broken", ["workspace/.mcp.json", "workspace/.claude/settings.json", "settings/policy.yaml"]
)
def test_doctor_finds_and_repairs_a_missing_file(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    home = set_up(monkeypatch)
    text = (home.folder / broken).read_text(encoding="utf-8")
    (home.folder / broken).unlink()

    assert cli.main(["doctor"]) == 1
    assert cli.main(["doctor", "--fix"]) == 0

    assert (home.folder / broken).read_text(encoding="utf-8") == text
    assert cli.main(["doctor"]) == 0


def test_doctor_finds_a_loosened_setting(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = set_up(monkeypatch)
    file = home.workspace / ".claude" / "settings.json"
    file.write_text(file.read_text(encoding="utf-8").replace('"Bash",', ""), encoding="utf-8")

    assert cli.main(["doctor"]) == 1
    assert "settings.json" in capsys.readouterr().out


def test_doctor_does_not_overwrite_broken_settings(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = set_up(monkeypatch)
    home.config.write_text("adapter: [", encoding="utf-8")

    assert cli.main(["doctor", "--fix"]) == 1

    assert home.config.read_text(encoding="utf-8") == "adapter: ["
    assert "no longer valid YAML" in capsys.readouterr().out


def test_a_missing_key_is_a_problem(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    set_up(monkeypatch)
    store.kept.clear()

    assert cli.main(["doctor"]) == 1


def test_undo_removes_key_and_files(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    home = set_up(monkeypatch)
    type_in(monkeypatch, "y")

    assert cli.main(["undo"]) == 0

    assert store.kept == {}
    assert not home.folder.exists()


def test_undo_asks_first(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    home = set_up(monkeypatch)
    type_in(monkeypatch, "")

    assert cli.main(["undo"]) == 0

    assert home.is_set_up
    assert store.kept


def test_undo_leaves_files_of_the_person(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)
    (home.folder / "my notes.txt").write_text("mine", encoding="utf-8")
    type_in(monkeypatch, "y")

    assert cli.main(["undo"]) == 0
    assert [file.name for file in home.folder.iterdir()] == ["my notes.txt"]


def test_an_unexpected_error_does_not_show_its_text(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: object) -> list[Finding]:
        raise RuntimeError(KEY)

    monkeypatch.setattr(FakeSetup, "examine", fail)
    type_in(monkeypatch, "", KEY)

    assert cli.main(["setup", "--without-claude"]) == 1

    log = Home.of("fake").log.read_text(encoding="utf-8")
    screen = capsys.readouterr()
    assert "RuntimeError at" in log
    assert KEY not in log + screen.out + screen.err


def test_claude_gets_neither_the_key_nor_dangerous_tools(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)

    connection = json.loads((home.workspace / ".mcp.json").read_text(encoding="utf-8"))
    settings = json.loads(
        (home.workspace / ".claude" / "settings.json").read_text(encoding="utf-8")
    )

    [server] = connection["mcpServers"].values()
    assert VARIABLE not in json.dumps(server)
    assert {"Bash", "PowerShell", "Read", "WebFetch"} <= set(settings["permissions"]["deny"])
    assert not any("write_note" in tool for tool in settings["permissions"]["allow"])
    assert (home.workspace / ".claude/skills/ticket-triage/SKILL.md").is_file()


def test_the_real_store_refuses_a_strange_name(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no name"):
        Home.of("../elsewhere")


def test_several_helpdesks_need_a_choice(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "installed", lambda: {"one": EntryPoint(), "two": EntryPoint()})

    assert cli.main(["doctor"]) == 1
    assert "--helpdesk NAME. Installed: one, two" in capsys.readouterr().err


def test_an_old_key_file_does_not_stay(store: MemoryStore, tmp_path: Path) -> None:
    file = tmp_path / "keys.json"
    file.write_text("{}", encoding="utf-8")

    KeyStore("fake", file).save({VARIABLE: KEY})

    assert not file.exists()


def test_a_new_setup_keeps_the_edited_settings_as_a_second_file(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)
    edited = home.config.read_text(encoding="utf-8") + "# my own line\n"
    home.config.write_text(edited, encoding="utf-8")

    home = set_up(monkeypatch)

    assert "# my own line" not in home.config.read_text(encoding="utf-8")
    before = home.config.with_name("saf.yaml.before")
    assert before.read_text(encoding="utf-8") == edited


def test_each_problem_is_shown_with_a_sign_and_the_advice_with_an_arrow(
    capsys: pytest.CaptureFixture[str],
) -> None:
    dialog.Terminal().show(Finding("problem", "x", "It is off.", "Switch it on.\nThen wait."))

    assert (
        capsys.readouterr().out == "  X   It is off.\n      -> Switch it on.\n         Then wait.\n"
    )


def test_two_installations_do_not_share_a_key(store: MemoryStore, tmp_path: Path) -> None:
    first = KeyStore("fake", tmp_path / "one" / "keys.json")
    second = KeyStore("fake", tmp_path / "two" / "keys.json")
    first.save({VARIABLE: KEY})
    second.save({VARIABLE: "FAKE_second"})

    assert second.delete([VARIABLE])

    assert first.load([VARIABLE]) == {VARIABLE: KEY}


class LockedStore(MemoryStore):
    locked = False

    def get_password(self, service: str, username: str) -> str | None:
        if self.locked:
            raise KeyringLocked("FAKE")
        return super().get_password(service, username)

    def delete_password(self, service: str, username: str) -> None:
        raise KeyringLocked("FAKE")


@pytest.mark.parametrize("is_locked", [True, False])
def test_undo_says_if_the_key_is_still_there(
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    is_locked: bool,
) -> None:
    locked = LockedStore()
    keyring.set_keyring(locked)
    home = set_up(monkeypatch)
    locked.locked = is_locked
    type_in(monkeypatch, "y")

    assert cli.main(["undo"]) == 1

    assert home.is_set_up
    assert "Unlock the password store" in "".join(capsys.readouterr())


@pytest.mark.parametrize("code", sorted(doctor.SERVER_PROBLEMS))
def test_each_problem_of_the_server_for_claude_says_what_to_do(
    store: MemoryStore,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    code: str,
) -> None:
    set_up(monkeypatch)

    def fail(self: FakeProbe) -> FakeProbe:
        raise ProbeError(code, "FAKE reason")

    monkeypatch.setattr(FakeProbe, "__enter__", fail)

    assert cli.main(["doctor"]) == 1

    shown = capsys.readouterr().out
    text, advice = doctor.SERVER_PROBLEMS[code]
    for words in ("setup", "doctor"):
        advice = advice.replace(f"{{{words}}}", f"support-agent {words}")
    assert f"  X   {text} It says: FAKE reason\n      -> {advice}\n" in shown


def test_a_half_finished_setup_can_be_undone(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*_: object) -> None:
        raise OSError("FAKE disk full")

    monkeypatch.setattr(settings, "write_settings", full)
    type_in(monkeypatch, "", KEY, "2")
    assert cli.main(["setup", "--without-claude"]) == 1
    home = Home.of("fake")
    assert store.kept and not home.is_set_up
    type_in(monkeypatch, "y")

    assert cli.main(["undo"]) == 0

    assert store.kept == {}
    assert not home.folder.exists()


def test_without_a_ticket_it_is_not_called_ready(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(FakeSetup, "tickets", lambda *_: [])
    type_in(monkeypatch, "", KEY)

    assert cli.main(["setup", "--without-claude"]) == 0

    text = capsys.readouterr().out
    assert "Connected, but not ready" in text
    assert "Ready. Start" not in text


def test_tickets_that_cannot_be_read_stop_the_setup(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: object) -> None:
        raise HelpdeskError(Finding("problem", "timeout", "It took too long.", "Try again."))

    monkeypatch.setattr(FakeSetup, "tickets", fail)
    type_in(monkeypatch, "", KEY)

    assert cli.main(["setup", "--without-claude"]) == 1

    assert "It took too long." in capsys.readouterr().out
    assert store.kept == {}


def test_a_command_with_a_space_can_be_copied(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPPORT_AGENT_COMMAND", "/home/FAKE person/support-agent")

    shown = home_module.command("setup")

    assert "'/home/FAKE person/support-agent' setup" in shown.replace('"', "'")


def test_undo_ends_where_only_the_file_holds_the_key(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A Linux computer over SSH: there is a store, but it stays locked."""
    locked = LockedStore()
    locked.locked = True
    monkeypatch.setattr(
        locked, "set_password", lambda *_: (_ for _ in ()).throw(KeyringLocked("FAKE"))
    )
    keyring.set_keyring(locked)
    home = set_up(monkeypatch)
    type_in(monkeypatch, "y")

    assert cli.main(["undo"]) == 0

    assert not home.folder.exists()
    assert "Unlock it and delete what is named 'support-agent'" in capsys.readouterr().out


def test_a_stopped_undo_can_be_repeated_with_a_locked_store(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = RefusingStore()
    keyring.set_keyring(locked)
    home = set_up(monkeypatch)
    delete = cli.App._delete_files

    def in_use(_: cli.App) -> None:
        raise PermissionError("FAKE in use")

    monkeypatch.setattr(cli.App, "_delete_files", in_use)
    type_in(monkeypatch, "y", "y")
    assert cli.main(["undo"]) == 1
    monkeypatch.setattr(cli.App, "_delete_files", delete)

    assert cli.main(["undo"]) == 0

    assert not home.folder.exists()


class RefusingStore(MemoryStore):
    """Like Windows without a signed-in person: its error belongs to no common kind."""

    def get_password(self, service: str, username: str) -> str | None:
        raise Exception("FAKE pywintypes.error")  # noqa: TRY002

    def set_password(self, service: str, username: str, password: str) -> None:
        self.get_password(service, username)

    def delete_password(self, service: str, username: str) -> None:
        self.get_password(service, username)


def test_a_repair_that_does_not_work_keeps_the_stored_address(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)
    before = home.config.read_text(encoding="utf-8")
    monkeypatch.setattr(
        FakeSetup,
        "examine",
        lambda *_: [Finding("problem", "no_connection", "No answer.", "Check it.", True)],
    )
    type_in(monkeypatch, *["https://wrong.example.test"] * 5)

    assert cli.main(["doctor", "--fix"]) == 1

    assert home.config.read_text(encoding="utf-8") == before
    assert list(store.kept.values()) == [KEY]


def test_a_new_key_for_the_same_address_is_kept(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_up(monkeypatch)
    problem = Finding("problem", "no_right", "FAKE right missing.", "Give it.", True)
    monkeypatch.setattr(FakeSetup, "examine", lambda *_: [problem])
    monkeypatch.setattr(
        FakeSetup, "repair", lambda _, __, access, ___: replace(access, keys={VARIABLE: "FAKE_new"})
    )

    assert cli.main(["doctor", "--fix"]) == 1

    assert list(store.kept.values()) == ["FAKE_new"]
