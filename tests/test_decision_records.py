"""docs/adr/README.md is the list of all decisions. Broken links: ``test_release_readiness.py``."""

from __future__ import annotations

import re
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "docs" / "adr"
STATUS = re.compile(r"^- \*\*Status:\*\* (?:Proposed|Accepted|Replaced|Rejected)\b", re.M)
AGAIN = re.compile(r"^- \*\*Decide again:\*\* \S", re.M)
DATE = re.compile(r"^- \*\*Date:\*\* \d{4}-\d{2}-\d{2}\b", re.M)


def problems(folder: Path) -> list[str]:
    records = sorted(folder.glob("ADR-*.md"))
    assert records, f"no records in {folder}"
    listed = (folder / "README.md").read_text(encoding="utf-8")
    bad = []
    for path in records:
        text = path.read_text(encoding="utf-8")
        number = path.name.split("-")[1]
        in_list = re.search(rf"^\| {number} \|.*\({re.escape(path.name)}\)", listed, re.M)
        checks = {
            "status": STATUS.search(text),
            "date": DATE.search(text),
            "decide again": AGAIN.search(text),
            "list": in_list,
        }
        bad += [f"{path.name}: {name}" for name, found in checks.items() if not found]
    return bad


def test_every_record_has_a_status_and_a_date_and_is_in_the_list() -> None:
    assert problems(FOLDER) == []


def test_what_is_missing_is_named(tmp_path: Path) -> None:
    good = "- **Status:** Proposed.\n- **Date:** 2026-01-02\n- **Decide again:** then.\n"
    (tmp_path / "ADR-001-a.md").write_text(good, encoding="utf-8")
    (tmp_path / "ADR-002-b.md").write_text("- **Status:** Maybe\n- **Date:** soon\n", "utf-8")
    (tmp_path / "README.md").write_text("| 001 | A | [a](ADR-001-a.md) |\n", encoding="utf-8")
    wrong = [f"ADR-002-b.md: {name}" for name in ("status", "date", "decide again", "list")]
    assert problems(tmp_path) == wrong
