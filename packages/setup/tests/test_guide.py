"""The setup with Claude as a guide: what Claude sees, and what happens without it."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from fake_setup import KEY, FakeSetup
from saf_setup import cli, guard, guide, workspace
from saf_setup.dialog import NoAnswer, Terminal
from saf_setup.doctor import Doctor
from saf_setup.home import Home
from saf_setup.probe import Probe
from test_setup_program import MemoryStore, set_up, store, type_in

__all__ = ["store"]  # the same prepared computer


class FakeClaude:
    """Stands for ``claude``: the person connects in the second window meanwhile, or not."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, connects: bool) -> None:
        self.words: list[str] = []
        self._connects = connects
        monkeypatch.setattr("saf_setup.cli.subprocess.run", self)

    def __call__(self, words: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.words = words
        if self._connects:
            assert cli.App("fake", Terminal()).connect() == 0
        return subprocess.CompletedProcess(words, 0)


def make_guide() -> guide.Guide:
    app = cli.App("fake", Terminal())

    def examine(listener: guide.Listener, fix: bool) -> int:
        return Doctor(listener, app.home, app.helpdesk, app.keys, app.record(), fix).run()

    return guide.Guide(app.home, app.helpdesk.how_to_get_access, examine)


def connect(monkeypatch: pytest.MonkeyPatch) -> Home:
    type_in(monkeypatch, "", KEY, "2")
    assert cli.main(["connect"]) == 0
    return Home.of("fake")


def test_the_person_is_asked_and_claude_guides(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    claude = FakeClaude(monkeypatch, connects=True)
    type_in(monkeypatch, "y", "", KEY, "2")

    assert cli.main(["setup"]) == 0

    assert claude.words[-1] == guide.FIRST_WORDS
    assert "Ready." in capsys.readouterr().out


def test_no_means_no_claude(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    claude = FakeClaude(monkeypatch, connects=False)
    type_in(monkeypatch, "n", "", KEY, "2")

    assert cli.main(["setup"]) == 0
    assert claude.words == []


def test_without_claude_code_nobody_is_asked(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(workspace, "claude_program", lambda: None)
    type_in(monkeypatch, "", KEY, "2")

    assert cli.main(["setup"]) == 0
    assert "was not found" in capsys.readouterr().out


def test_if_claude_ends_too_early_the_program_goes_on(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    FakeClaude(monkeypatch, connects=False)
    type_in(monkeypatch, "y", "", KEY, "2")

    assert cli.main(["setup", "--with-claude"]) == 0


def test_claude_gets_only_the_three_tools(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = Home.of("fake")
    words = guide.claude_command(home, "claude")

    rules = json.loads(Path(words[words.index("--settings") + 1]).read_text(encoding="utf-8"))
    assert "--strict-mcp-config" in words
    assert set(workspace.NO_TOOLS) <= set(rules["permissions"]["deny"])
    assert rules["permissions"]["allow"] == ["mcp__support-agent-setup__setup_status"]
    assert words[words.index("--tools") + 1].split(",") == list(guard.HARMLESS)
    assert asked(rules, "mcp__support-agent-setup__repair_setup") == 0
    assert asked(rules, "mcp__support-agent__write_note") == guard.REFUSED


def asked(rules: dict[str, Any], tool: object) -> int:
    """What the rule in the settings answers, started as Claude Code starts it."""
    [entry] = rules["hooks"]["PreToolUse"]
    [hook] = entry["hooks"]
    assert (entry["matcher"], hook["onFailure"]) == ("*", "block")
    question = json.dumps({"tool_name": tool}) if tool != "broken" else "{"
    done = subprocess.run(  # noqa: S603 - the program of this project
        [hook["command"], *hook["args"]], input=question.encode(), capture_output=True, check=False
    )
    return done.returncode


@pytest.mark.parametrize(
    "tool",
    [
        *("Bash", "Read", "WebFetch", "SendMessage", "RemoteTrigger", "PublishPlugin", "Workflow"),
        *("CronCreate", "PushNotification", "ShareOnboardingGuide", "ToolOfNextYear"),
        *("mcp__mail__send", "mcp__support-agent-other__x", "broken", None),
    ],
)
def test_every_other_tool_is_refused_also_a_new_one(tool: object) -> None:
    rules = workspace.expected_files(Home.of("fake"))
    [settings] = [content for file, content in rules.items() if file.name == "settings.json"]

    assert asked(settings, tool) == guard.REFUSED
    assert asked(settings, "mcp__support-agent__write_note") == 0
    assert asked(settings, "Skill") == 0


def test_the_first_status_explains_how_to_get_access(store: MemoryStore) -> None:
    status = make_guide().status()

    assert (status["connected"], status["ready"]) == (False, False)
    assert status["how_to_get_access"] == FakeSetup.how_to_get_access


def test_claude_sees_no_key_no_address_and_no_subject(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(monkeypatch)

    status = make_guide().status()

    text = json.dumps(status)
    assert status["ready"] and status["test_tickets"] == ["12"]
    assert KEY not in text and "example.test" not in text and "subject" not in text


def test_a_repair_through_claude(store: MemoryStore, monkeypatch: pytest.MonkeyPatch) -> None:
    home = connect(monkeypatch)
    (home.workspace / ".mcp.json").unlink()
    helper = make_guide()

    assert helper.status()["repair_can_help"]
    assert helper.repair()["ready"]


def test_a_repair_that_needs_the_person_stops(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect(monkeypatch)
    monkeypatch.setattr(FakeSetup, "good", "https://moved.example.test")

    report = make_guide().repair()

    assert not report["ready"]
    assert "open the connect window" in report["next"]


@pytest.mark.parametrize("question", ["secret", "ask", "confirm"])
def test_claude_never_answers_for_the_person(question: str) -> None:
    with pytest.raises(NoAnswer):
        getattr(guide.Listener(), question)("anything")


def test_the_real_server_offers_its_tools(tmp_path: Path) -> None:
    program = (
        "from pathlib import Path; from saf_setup import guide; from saf_setup.home import Home;"
        "helper = guide.Guide(Home('fake', Path('nowhere')), 'ask', lambda *_: 0);"
        "guide.build_server(helper).run('stdio')"
    )
    with Probe({"command": sys.executable, "args": ["-c", program]}) as server:
        assert server.tools() == {guide.STATUS, guide.REPAIR, guide.WINDOW}


@pytest.mark.parametrize(
    ("answer", "is_good"),
    [
        *(("2.1.295 (Claude Code)", True), ("2.1.1000", True), ("3.0.0", True)),
        *(("2.1.294 (Claude Code)", False), ("1.9.999", False), ("", False), ("error", False)),
    ],
)
def test_an_old_claude_would_not_keep_to_the_rule(
    monkeypatch: pytest.MonkeyPatch, answer: str, is_good: bool
) -> None:
    done = subprocess.CompletedProcess(["claude"], 0, stdout=answer)
    monkeypatch.setattr("saf_setup.workspace.subprocess.run", lambda *_, **__: done)

    assert workspace.is_new_enough("claude") is is_good


def test_an_old_claude_does_not_guide(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    claude = FakeClaude(monkeypatch, connects=True)
    monkeypatch.setattr(workspace, "is_new_enough", lambda _: False)
    type_in(monkeypatch, "", KEY, "2")

    assert cli.main(["setup", "--with-claude"]) == 1, "connected, but Claude must be updated"
    assert claude.words == []
    assert "goes on without it" in capsys.readouterr().out


def test_a_changed_skill_is_found_and_repaired(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = set_up(monkeypatch)
    skill = home.workspace / ".claude" / "skills" / "ticket-triage" / "SKILL.md"
    right = skill.read_text(encoding="utf-8")
    skill.write_text("Something else", encoding="utf-8")

    assert workspace.changed_files(home) == ["skill ticket-triage"]
    assert cli.main(["doctor", "--fix"]) == 0
    assert skill.read_text(encoding="utf-8") == right


def test_start_refuses_an_old_claude_and_repairs_an_old_folder(
    store: MemoryStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    home = set_up(monkeypatch)
    file = home.workspace / ".claude" / "settings.json"
    file.write_text("{}", encoding="utf-8")
    started = FakeClaude(monkeypatch, connects=False)

    monkeypatch.setattr(workspace, "is_new_enough", lambda _: False)
    assert cli.main(["start"]) == 1
    assert "claude update" in "".join(capsys.readouterr())
    assert started.words == []

    monkeypatch.setattr(workspace, "is_new_enough", lambda _: True)
    assert cli.main(["start"]) == 0
    assert workspace.changed_files(home) == []
    assert json.loads(file.read_text(encoding="utf-8"))["disableAllHooks"] is False
    assert "--strict-mcp-config" in started.words
