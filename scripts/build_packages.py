#!/usr/bin/env python3
"""Build the packages of a release into one folder.

Besides the wheels it writes ``saf-packages.txt``. Installing with that file takes these wheels and
never looks for our names on a package index, where somebody else could register them.

Usage: python scripts/build_packages.py FOLDER
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
#: What an installation needs. ticket-sim, evals and testkit are for development.
PACKAGES = ("adapter-sdk", "storage-sqlite", "core", "mcp-server", "setup")
LIST, SUMS = "saf-packages.txt", "SHA256SUMS"


def uv() -> list[str]:
    return ["uv"] if shutil.which("uv") else [sys.executable, "-m", "uv"]


def build_wheel(source: Path, folder: Path) -> str:
    """Build one package; the file name of its wheel."""
    before = {path.name for path in folder.glob("*.whl")}
    command = [*uv(), "build", "--wheel", "-o", str(folder), str(source.resolve())]
    done = subprocess.run(command, cwd=ROOT, check=False, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"{source} was not built:\n{done.stderr.strip()[-2000:]}")
    (name,) = {path.name for path in folder.glob("*.whl")} - before
    return name


def build(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if any(folder.iterdir()):
        raise SystemExit(f"{folder} is not empty")
    names = [build_wheel(ROOT / "packages" / name, folder) for name in PACKAGES]
    text = "# Install in this folder: uv pip install --python .venv -r saf-packages.txt ADAPTER\n"
    lines = text + "".join(f"./{name}\n" for name in names)
    (folder / LIST).write_text(lines, encoding="utf-8", newline="\n")
    sums = (
        f"{hashlib.sha256((folder / name).read_bytes()).hexdigest()}  {name}\n"
        for name in (*names, LIST)
    )
    (folder / SUMS).write_text("".join(sums), encoding="utf-8", newline="\n")


def main(argv: Sequence[str]) -> int:
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__, file=sys.stderr)
        return 2
    build(Path(argv[0]).resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
