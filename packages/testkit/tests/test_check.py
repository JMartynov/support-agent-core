"""The command for all local checks, on small made-up repositories with real git."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from saf_testkit.affected.changes import git_folder
from saf_testkit.check.cli import main
from saf_testkit.check.results import Result, load, save, tree_of
from saf_testkit.check.settings import SettingsError, arguments
from saf_testkit.check.settings import load as load_settings

SETTINGS = """
[project]
name = "shop"
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
[tool.saf-check]
commands = ["python lint.py"]
"""
FILES = {
    ".gitignore": "__pycache__/\n",
    "pyproject.toml": SETTINGS,
    "lint.py": "print('fine')\n",
    "src/shop.py": "def price():\n    return 1\n",
    "tests/test_shop.py": """import pytest
from shop import price

def test_price():
    assert price() == 1

def test_later():
    pytest.skip("not on this computer")
""",
}


def git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    command = ["git", "-C", str(repo), *identity, *args]
    done = subprocess.run(command, check=True, capture_output=True, text=True)  # noqa: S603
    return done.stdout.strip()


@pytest.fixture(scope="module")
def template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("check") / "shop"
    for name, text in FILES.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "base")
    git(folder, "update-ref", "refs/remotes/origin/main", "main")
    git(folder, "switch", "-qc", "work")
    return folder


@pytest.fixture
def repo(tmp_path: Path, template: Path) -> Path:
    return shutil.copytree(template, tmp_path / "shop")


def commit(repo: Path, name: str, text: str | None) -> None:
    path = repo / name
    if text is None:
        path.unlink()
    else:
        path.write_text(text, "utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "work")


def check(repo: Path, *more: str) -> int:
    return main(["--repo", str(repo), *more])


def stored(repo: Path) -> Result:
    result = load(repo, tree_of(repo))
    assert result is not None
    return result


def may_push(repo: Path, monkeypatch: pytest.MonkeyPatch, commit_id: str | None = None) -> bool:
    sent = commit_id or git(repo, "rev-parse", "HEAD")
    line = f"refs/heads/work {sent} refs/heads/work {'0' * 40}\n"
    monkeypatch.setattr("sys.stdin", io.StringIO(line))
    return check(repo, "--before-push") == 0


def test_a_passed_check_is_stored_and_allows_the_push(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, "src/shop.py", "def price():\n    return 1  # euro\n")
    assert not may_push(repo, monkeypatch)
    assert "was not checked" in capsys.readouterr().err
    assert check(repo) == 0
    result = stored(repo)
    assert result.ok and result.steps == {"python lint.py": "ok", "affected tests": "ok"}
    assert result.skipped == ["test_later: not on this computer"]
    assert result.commit == git(repo, "rev-parse", "HEAD")
    assert result.base == git(repo, "rev-parse", "main")
    assert "PASSED" in capsys.readouterr().out
    assert may_push(repo, monkeypatch)
    assert git(repo, "status", "--porcelain") == ""


def test_the_same_content_under_another_message_counts(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    commit(repo, "notes.txt", "x\n")
    save(repo, _result(repo, ok=True))
    git(repo, "commit", "-q", "--amend", "-m", "better words")
    assert may_push(repo, monkeypatch)
    commit(repo, "notes.txt", "y\n")
    assert not may_push(repo, monkeypatch)


def _result(repo: Path, *, ok: bool) -> Result:
    return Result(tree_of(repo), "c", "b", "2026-01-01T00:00:00+00:00", ok, {})


@pytest.mark.parametrize(
    ("name", "text", "step"),
    [
        ("src/shop.py", "def price():\n    return 2\n", "affected tests"),
        ("lint.py", "raise SystemExit('a mistake')\n", "python lint.py"),
    ],
)
def test_a_failed_check_refuses_the_push(
    repo: Path, monkeypatch: pytest.MonkeyPatch, name: str, text: str, step: str
) -> None:
    commit(repo, name, text)
    assert check(repo) == 1
    assert stored(repo).steps[step] == "failed"
    assert not may_push(repo, monkeypatch)


@pytest.mark.parametrize("text", [None, "def test_price():\n    pass\n"])
def test_a_deleted_or_shortened_test_needs_a_reason(repo: Path, text: str | None) -> None:
    commit(repo, "tests/test_shop.py", text)
    assert check(repo) == 1 and not stored(repo).ok
    assert check(repo, "--reason", "  ") == 1
    assert check(repo, "--reason", "the function is gone") == 0
    result = stored(repo)
    word = "deleted" if text is None else "changed"
    assert result.ok and result.reason == "the function is gone"
    assert result.old_tests[0].startswith(f"{word}: tests/test_shop.py")


def test_a_new_test_and_added_lines_need_no_reason(repo: Path) -> None:
    more = FILES["tests/test_shop.py"] + "\ndef test_more():\n    pass\n"
    (repo / "tests/test_new.py").write_text("def test_n():\n    pass\n", "utf-8")
    commit(repo, "tests/test_shop.py", more)
    assert check(repo) == 0 and stored(repo).old_tests == []


def test_changes_without_a_commit_are_checked_but_not_stored(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "src/shop.py").write_text("def price():\n    return 1.0\n", "utf-8")
    assert check(repo) == 0
    assert load(repo, tree_of(repo)) is None
    assert "not stored" in capsys.readouterr().out


def test_a_forgotten_file_is_seen_whatever_git_is_told_to_show(repo: Path) -> None:
    git(repo, "config", "status.showUntrackedFiles", "no")
    (repo / "src/extra.py").write_text("x = 1\n", "utf-8")
    commit_text = "from extra import x\n\ndef price():\n    return x\n"
    (repo / "src/shop.py").write_text(commit_text, "utf-8")
    git(repo, "commit", "-qam", "forgotten")
    assert check(repo) == 0
    assert load(repo, tree_of(repo)) is None


def test_another_base_is_no_answer_for_the_push(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    commit(repo, "src/shop.py", "def price():\n    return 2\n")
    assert check(repo, "--base", "HEAD") == 0
    assert "not stored" in capsys.readouterr().out
    assert load(repo, tree_of(repo)) is None


def test_a_damaged_result_counts_as_none(repo: Path) -> None:
    path = save(repo, _result(repo, ok=True))
    for text in ("{", "[]", json.dumps({"ok": True})):
        path.write_text(text, "utf-8")
        assert load(repo, tree_of(repo)) is None


def test_a_deleted_branch_and_an_unknown_commit(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert may_push(repo, monkeypatch, "0" * 40)
    assert not may_push(repo, monkeypatch, "1" * 40)


def test_git_itself_asks_before_a_push(repo: Path, tmp_path: Path) -> None:
    """The installed file, started by a real push to a folder."""
    git(repo, "init", "-q", "--bare", str(tmp_path / "there"))
    git(repo, "remote", "add", "there", str(tmp_path / "there"))
    assert check(repo, "--install") == 0
    assert check(repo, "--install") == 0  # again: the own file is replaced
    commit(repo, "notes.txt", "x\n")
    push = ["git", "-C", str(repo), "push", "-q", "there", "work"]
    refused = subprocess.run(push, capture_output=True, text=True, check=False)  # noqa: S603
    assert refused.returncode != 0 and "was not checked" in refused.stderr
    save(repo, _result(repo, ok=True))
    subprocess.run(push, check=True, capture_output=True)  # noqa: S603


def test_an_existing_hook_is_never_replaced(repo: Path) -> None:
    path = git_folder(repo) / "hooks" / "pre-push"
    path.parent.mkdir(exist_ok=True)
    path.write_text("#!/bin/sh\necho mine\n", "utf-8")
    assert check(repo, "--install") == 2
    assert "mine" in path.read_text("utf-8")
    path.unlink()
    assert check(repo, "--install") == 0
    text = path.read_text("utf-8")
    python = next(line for line in text.splitlines() if line.startswith("python="))
    path.write_text(text.replace(python, 'python="/gone/python"'), "utf-8", newline="\n")
    words = arguments("bash pre-push")
    assert words
    done = subprocess.run(  # noqa: S603
        [words[0], path.as_posix()], capture_output=True, text=True, check=False
    )
    assert done.returncode == 1 and "--install" in done.stderr
    git(repo, "config", "core.hooksPath", "elsewhere")
    assert check(repo, "--install") == 2


def test_a_repository_without_python_has_its_own_file(repo: Path) -> None:
    (repo / "pyproject.toml").unlink()
    with pytest.raises(SettingsError, match="commands"):
        load_settings(repo)
    text = 'affected_tests = false\ncommands = ["bash ok.sh"]\n'
    (repo / "saf-check.toml").write_text(text, "utf-8")
    commit(repo, "ok.sh", "exit 0\n")
    assert check(repo) == 0
    assert stored(repo).steps == {"bash ok.sh": "ok"}


@pytest.mark.parametrize(
    "text",
    [
        "commands = []",
        "commands = [1]",
        'command = ["x"]',
        "commands = [",
        'commands = ["\\"x"]',
        'commands = ["python x"]\naffected_tests = "true"',
    ],
)
def test_settings_that_check_nothing_are_refused(repo: Path, text: str) -> None:
    (repo / "saf-check.toml").write_text(text, "utf-8")
    assert check(repo) == 2


def test_a_missing_program_fails(repo: Path) -> None:
    assert arguments("no-such-program-here --all") is None
    commit(repo, "saf-check.toml", 'commands = ["no-such-program-here"]\naffected_tests = false\n')
    assert check(repo) == 1


@pytest.mark.skipif(os.name != "nt", reason="only Windows has two programs with this name")
def test_windows_uses_the_bash_of_git() -> None:
    words = arguments("bash x.sh")
    assert words and "system32" not in words[0].lower()
