#!/usr/bin/env python3
"""Is a repository ready to be released?

Checks licence file, broken links in Markdown files and fields that only the owner can fill, such as
the address of the pilot form. Open fields are a warning in a draft and an error with
``--strict-publish``: nothing can be published with a placeholder in it by accident. Then the
results of the slow tests are needed, too (``release_evidence.py``).

Usage: python scripts/check_release.py [--root PATH] [--strict-publish]
Exit code 0 when ready, 1 otherwise. Prints a JSON report.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_evidence  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SKIP = frozenset({".git", ".venv", "node_modules", "dist", "__pycache__", "state"})
#: Built from parts: this file must not count as an open field itself.
MARKERS = tuple(
    f"<{name}>" for name in ("WAITLIST_URL", "IMPRESSUM_NOT_FILLED", "PRIVACY_NOTICE_NOT_FILLED")
)
CHECKLIST = Path("docs") / "triage-kit" / "legal-checklist-de.md"
OPEN_ITEM = "- [ ] OWNER_REQUIRED"
#: The items below this heading are due before the first invoice, not before the release.
LATER = re.compile(r"^## .*first paid invoice", re.I | re.M)
FENCE = re.compile(r"^( *)(```+|~~~+).*?^\1\2`*~*[ ]*$", re.M | re.S)
CODE = re.compile(r"`[^`\n]*`")
LINK = re.compile(r"\]\(\s*(<[^>\n]*>|[^)\n]*?)(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'))?\s*\)")
REFERENCE = re.compile(r"^ {0,3}\[[^\]\n]+\]:\s*(<[^>\n]*>|\S*[./#]\S*)", re.M)
HTML = re.compile(r"<(?:a|img)\b[^>]*?\b(?:href|src)=[\"']?([^\"'\s>]+)", re.I)
HEADING = re.compile(r"^#{1,6} +(.+?) *#*$", re.M)
#: Not a file of this repository: another address, or a place on the same page.
OUTSIDE = re.compile(r"[a-z][a-z0-9+.-]*:|//", re.I)


def files(root: Path, suffix: str) -> Iterator[Path]:
    """Files of the repository; an installed environment next to them is not even opened."""
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(set(folders) - SKIP)
        yield from (Path(folder) / name for name in sorted(names) if name.endswith(suffix))


def links(text: str) -> Iterator[str]:
    """Targets of the links in a Markdown text, without code."""
    text = CODE.sub("", FENCE.sub("", text))
    for pattern in (LINK, REFERENCE, HTML):
        for match in pattern.finditer(text):
            yield match.group(1).strip("<>")


def anchors(text: str) -> set[str]:
    """The places that ``#name`` can mean, named as GitHub names them."""
    found: set[str] = set()
    for title in HEADING.findall(FENCE.sub("", text)):
        plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).strip().lower()
        slug = re.sub(r"[^\w\- ]", "", plain).replace(" ", "-")
        number = 1
        name = slug
        while name in found:
            name, number = f"{slug}-{number}", number + 1
        found.add(name)
    return found | {"top"} | set(re.findall(r"<\w+ [^>\n]*?\b(?:id|name)=\"([^\"]+)\"", text))


def leads_nowhere(root: Path, page: Path, target: str) -> bool:
    name, _, place = target.partition("#")
    goal = (page.parent / unquote(name)).resolve() if name else page
    if not goal.is_relative_to(root) or not goal.exists():
        return True
    if not place or goal.suffix != ".md":
        return False
    return unquote(place).lower() not in anchors(goal.read_text(encoding="utf-8"))


def broken_links(root: Path) -> list[str]:
    found = []
    for path in files(root, ".md"):
        for target in links(path.read_text(encoding="utf-8")):
            if f"<{target}>" in MARKERS or OUTSIDE.match(target):
                continue
            if leads_nowhere(root, path, target):
                found.append(f"{path.relative_to(root).as_posix()}: {target}")
    return found


def open_fields(root: Path) -> list[str]:
    """What only the owner can fill: placeholders in documents, open items of the checklist."""
    found = []
    for path in files(root, ".md"):
        name = path.relative_to(root)
        if name.parts[0] == "docs":
            continue  # the documents explain the placeholders; what readers fill in is outside
        text = path.read_text(encoding="utf-8")
        found += [f"{name.as_posix()}: {marker}" for marker in MARKERS if marker in text]
    if (root / CHECKLIST).is_file():
        now = LATER.split((root / CHECKLIST).read_text(encoding="utf-8"), maxsplit=1)[0]
        found += [
            f"{CHECKLIST.as_posix()}: {line.strip()}"
            for line in now.splitlines()
            if line.lstrip().startswith(OPEN_ITEM)
        ]
    return found


def check(root: Path, strict: bool = False) -> dict[str, object]:
    root = root.resolve()
    errors = [f"broken link in {item}" for item in broken_links(root)]
    errors += [
        f"{name} is missing"
        for name in ("LICENSE", "README.md", "SECURITY.md", "CHANGELOG.md")
        if not (root / name).is_file()
    ]
    waiting = open_fields(root)
    evidence = release_evidence.problems(root) if strict else []
    status = "READY"
    if waiting:
        status = "BLOCKED_OWNER_ACTION"
    if errors or evidence:
        status = "NOT_READY"
    return {
        "ok": not errors and not (strict and waiting) and not evidence,
        "status": status,
        "errors": errors,
        "owner_required": waiting,
        "slow_tests": evidence,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument(
        "--strict-publish", action="store_true", help="open owner fields are errors"
    )
    args = parser.parse_args(argv)
    report = check(args.root, args.strict_publish)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
