"""Every line of docs/threats.md names tests that exist, or says "No test"."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROOF = re.compile(r"`(?P<file>[\w./-]+)::(?P<test>test_\w+)`")


def lines(text: str) -> list[str]:
    rows = [line for line in text.splitlines() if line.startswith("| ")]
    return [row for row in rows if not row.startswith(("| Who |", "| --- |"))]


def is_proved(line: str) -> bool:
    last = line.rstrip(" |").rsplit(" | ", 1)[-1]
    if last.startswith("No test"):
        return True
    return all(map(exists, last.split(", ")))


def exists(name: str) -> bool:
    proof = PROOF.fullmatch(name)
    if proof is None or not (ROOT / proof["file"]).is_file():
        return False
    code = (ROOT / proof["file"]).read_text(encoding="utf-8")
    return re.search(rf"def {proof['test']}\(", code) is not None


def test_every_threat_names_a_test_or_says_that_there_is_none() -> None:
    found = lines((ROOT / "docs" / "threats.md").read_text(encoding="utf-8"))
    assert len(found) > 5
    assert [line for line in found if not is_proved(line)] == []


def test_a_wrong_line_is_found() -> None:
    here = Path(__file__).resolve().relative_to(ROOT).as_posix()
    good, *bad = (
        f"| a | b | c | `{here}::test_a_wrong_line_is_found` |",
        f"| a | b | c | `{here}::test_a_wrong_line` |",
        "| a | b | c | `tests/no_such_file.py::test_a_wrong_line_is_found` |",
        f"| a | b | c | `{here}::test_a_wrong_line_is_found`, `{here}::test_a_wrong_line` |",
        "| a | b | c | tested |",
        "| a | b | c |  |",
    )
    assert is_proved(good)
    assert not any(map(is_proved, bad))
