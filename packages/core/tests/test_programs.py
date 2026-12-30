"""A program is started only from a folder that PATH names in full, never from the current one."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from saf_core import identity
from saf_core.programs import find_program, windows_program


def _plant(folder: Path, name: str) -> Path:
    folder.mkdir(exist_ok=True)
    program = folder / (f"{name}.exe" if sys.platform == "win32" else name)
    program.touch()
    program.chmod(0o755)
    return program


@pytest.fixture
def current(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The current folder, with a planted git, as Windows searches it by default."""
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    folder = tmp_path / "current"
    _plant(folder, "git")
    _plant(folder / "bin", "git")
    monkeypatch.chdir(folder)
    return folder


@pytest.mark.parametrize("entries", [[], [""], ["."], ["bin"], ["", ".", "bin"]])
def test_a_planted_git_is_never_started(
    current: Path, monkeypatch: pytest.MonkeyPatch, entries: list[str]
) -> None:
    started: list[Any] = []
    monkeypatch.setenv("PATH", os.pathsep.join(entries))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: started.append(a))
    assert identity._checkout_commit(current, current) is None
    assert started == []


def test_git_is_started_by_its_full_path(
    current: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = _plant(tmp_path / "installed", "git")
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", str(installed.parent)]))
    started: list[str] = []

    def run(command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        started.append(command[0])
        return subprocess.CompletedProcess(command, 0, "out\n")

    monkeypatch.setattr(subprocess, "run", run)
    assert identity._git(current, "status") == "out"
    assert [Path(name) for name in started] == [installed]


def test_a_folder_with_the_name_is_no_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "git.exe").mkdir()
    (tmp_path / "git").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path))
    assert find_program("git") is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows starts scripts by their ending")
def test_a_script_is_found_only_if_the_caller_can_start_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "claude.cmd"
    script.touch()
    monkeypatch.setenv("PATH", str(tmp_path))
    assert find_program("claude") is None
    assert find_program("claude", (".exe", ".cmd")) == str(script)


def test_a_program_of_windows_is_found_without_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "System32" / "taskkill.exe"
    file.parent.mkdir()
    file.write_bytes(b"MZ")
    file.chmod(0o755)
    monkeypatch.setenv("SYSTEMROOT", str(tmp_path))
    monkeypatch.setenv("PATH", "")
    assert windows_program("taskkill") == str(file)
    assert windows_program("missing") is None
