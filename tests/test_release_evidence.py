"""A release stops without the results of the slow tests, or with those of another commit."""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_release  # noqa: E402
import release_evidence as evidence  # noqa: E402

RESULT = """
[[result]]
suite = "slow"
commit = "{commit}"
result = "{result}"
date = 2026-01-02
"""


def _git(root: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *who, *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def _commit(root: Path, name: str, text: str) -> str:
    (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", name)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def tested(tmp_path: Path) -> tuple[Path, str]:
    _git(tmp_path, "init", "-q")
    for name in ("LICENSE", "README.md", "SECURITY.md", "CHANGELOG.md"):
        (tmp_path / name).write_text("text\n", encoding="utf-8")
    (tmp_path / evidence.FILE).write_text('required = ["slow"]\n', encoding="utf-8")
    return tmp_path, _commit(tmp_path, "code.py", "x = 1\n")


def _write(root: Path, commit: str, result: str = "passed") -> None:
    text = 'required = ["slow"]\n' + RESULT.format(commit=commit, result=result)
    _commit(root, evidence.FILE, text)


def test_the_result_of_this_code_is_enough(tested: tuple[Path, str]) -> None:
    root, commit = tested
    _write(root, commit)
    _commit(root, "CHANGELOG.md", "released\n")
    assert evidence.problems(root) == []
    assert check_release.check(root, strict=True)["ok"]


def test_a_later_change_of_the_code_needs_a_new_result(tested: tuple[Path, str]) -> None:
    root, commit = tested
    _write(root, commit)
    _commit(root, "code.py", "x = 2\n")
    assert "older than a change of code.py" in evidence.problems(root)[0]
    report = check_release.check(root, strict=True)
    assert not report["ok"] and report["status"] == "NOT_READY"
    assert check_release.check(root)["ok"]  # a draft on a branch does not need it


@pytest.mark.parametrize(
    ("commit", "result", "why"),
    [
        ("a" * 40, "passed", "not part of"),
        ("abc", "passed", "whole commit"),
        ("", "failed", "did not pass"),
    ],
)
def test_a_result_that_says_nothing(
    tested: tuple[Path, str], commit: str, result: str, why: str
) -> None:
    root, tested_commit = tested
    _write(root, commit or tested_commit, result)
    assert why in evidence.problems(root)[0]


@pytest.mark.parametrize("text", [None, "", "required = []", "required = [", 'required = ["slow"]'])
def test_nothing_written_stops_it(tested: tuple[Path, str], text: str | None) -> None:
    root, _ = tested
    (root / evidence.FILE).unlink()
    if text is not None:
        (root / evidence.FILE).write_text(text, encoding="utf-8")
    assert len(evidence.problems(root)) == 1


@pytest.mark.parametrize(
    ("results", "note", "why"),
    [
        (("passed", "failed"), "", "did not pass"),
        (("failed", "passed"), "", "no note"),
        (("failed", "passed"), "The disk was full.", None),
    ],
)
def test_a_failed_run_counts_too(
    tested: tuple[Path, str], results: tuple[str, ...], note: str, why: str | None
) -> None:
    root, commit = tested
    text = "".join(RESULT.format(commit=commit, result=result) for result in results)
    _commit(root, evidence.FILE, f'required = ["slow"]\n{text}note = "{note}"\n')
    found = evidence.problems(root)
    assert (why in found[0]) if why else found == []


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda text, commit: text.replace(commit, commit[:12]), "whole commit"),
        (lambda text, _: re.sub(r"date = (\S+)", r'date = "\1"', text), "needs suite"),
        (lambda text, _: text.replace('"failed"', '"Failed"'), "needs the result"),
    ],
)
def test_a_failed_result_with_a_mistake_is_not_overlooked(
    tested: tuple[Path, str], change: Callable[[str, str], str], why: str
) -> None:
    root, commit = tested
    good, bad = (RESULT.format(commit=commit, result=r) for r in ("passed", "failed"))
    _commit(root, evidence.FILE, f'required = ["slow"]\n{good}{change(bad, commit)}')
    assert why in evidence.problems(root)[0]


def test_the_date_decides_which_result_is_the_last(tested: tuple[Path, str]) -> None:
    root, commit = tested
    failed, passed = (
        RESULT.format(commit=commit, result=result).replace("2026-01-02", day)
        for result, day in (("failed", "2026-12-31"), ("passed", "2026-12-29"))
    )
    text = f'required = ["slow"]\n{failed}{passed}note = "The report is in a folder."\n'
    _commit(root, evidence.FILE, text)
    assert "did not pass" in evidence.problems(root)[0]


def test_the_command_for_other_repositories(tested: tuple[Path, str]) -> None:
    root, commit = tested
    assert evidence.main(["--root", str(root)]) == 1
    _write(root, commit)
    assert evidence.main(["--root", str(root)]) == 0


def test_the_list_cannot_be_shortened_after_the_tests(tested: tuple[Path, str]) -> None:
    root, _ = tested
    commit = _commit(root, evidence.FILE, 'required = ["slow", "slower"]\n')
    _write(root, commit)  # only "slow" is left
    assert "another list" in evidence.problems(root)[0]


def test_this_repository_names_its_slow_tests() -> None:
    root = Path(evidence.__file__).resolve().parents[1]
    assert all("names no required" not in p and "cannot" not in p for p in evidence.problems(root))
