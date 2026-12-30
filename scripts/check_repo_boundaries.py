#!/usr/bin/env python3
"""Check repository, licence and adapter boundaries of the Support Agent Framework.

Always checks this repository (support-agent-core). Sibling repositories are checked when they sit
next to it in the same workspace folder; missing siblings are reported as skipped, not as errors.

Private names are not written here, because this file is public: a private sibling repository may
hold them in ``private-names.json``. Without such a file the check says so under "skipped".

Exit code 0 when no boundary is violated, 1 otherwise. Prints a JSON report.
Usage: python scripts/check_repo_boundaries.py [--root PATH] [--workspace PATH]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tomllib
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CORE = "support-agent-core"
SKIP_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
    }
)
PHP_SUFFIXES = frozenset({".php", ".phtml", ".php3", ".php4", ".php5", ".php7", ".phps"})
MAX_TEXT_BYTES = 2_000_000
# Files allowed to *mention* adapters and private settings files: documentation, the files for AI
# coding agents, and this checker with its own tests. Private names are allowed nowhere.
CONTENT_EXEMPT_TOP = frozenset({"docs", ".agents", ".claude"})
CONTENT_EXEMPT_FILES = frozenset(
    {"AGENTS.md", "README.md", "scripts/check_repo_boundaries.py", "tests/test_repo_boundaries.py"}
)

# Expected licence per repository: (file name, markers that must all appear in it).
LICENCES: dict[str, tuple[str, tuple[str, ...]]] = {
    CORE: ("LICENSE", ("MIT License",)),
    "saf-adapter-hs": ("LICENSE", ("MIT License",)),
    "adapter-osticket": ("LICENSE", ("MIT License",)),
    "osticket-ai-bridge": ("LICENSE", ("GNU GENERAL PUBLIC LICENSE", "Version 2, June 1991")),
}

REQUIRED_PATHS: dict[str, tuple[str, ...]] = {
    CORE: (
        "README.md",
        "SECURITY.md",
        "CONTRIBUTING.md",
        "CODEOWNERS",
        ".editorconfig",
        ".gitignore",
        ".pre-commit-config.yaml",
        ".gitleaks.toml",
        "pyproject.toml",
        "uv.lock",
        ".github/workflows/ci.yml",
        "docs/adr/ADR-011-core-license.md",
        "scripts/check_repo_boundaries.py",
        "packages/adapter-sdk/src/saf_adapter_sdk/__init__.py",
        "packages/storage-sqlite/src/saf_storage_sqlite/__init__.py",
        "packages/core/src/saf_core/__init__.py",
        "packages/mcp-server/src/saf_mcp_server/__init__.py",
        "packages/evals/src/saf_evals/__init__.py",
        "packages/ticket-sim/src/saf_ticket_sim/__init__.py",
        "packages/testkit/src/saf_testkit/__init__.py",
    ),
    "saf-adapter-hs": (
        "README.md",
        "pyproject.toml",
        ".gitignore",
        ".gitleaks.toml",
        ".github/workflows/ci.yml",
        "src/saf_adapter_hs/__init__.py",
    ),
    "adapter-osticket": (
        "README.md",
        "pyproject.toml",
        ".gitignore",
        ".gitleaks.toml",
        ".github/workflows/ci.yml",
        "src/saf_adapter_osticket/__init__.py",
    ),
    "osticket-ai-bridge": (
        "README.md",
        "composer.json",
        ".github/workflows/php-ci.yml",
        "scripts/build_release.sh",
        "scripts/check_php_safety.sh",
        "include/plugins/ai-bridge/plugin.php",
        "include/plugins/ai-bridge/api/endpoints.php",
        "include/plugins/ai-bridge/dev-only/test_endpoints.php",
    ),
}

PRIVATE_NAMES_FILE = "private-names.json"
NO_NAME = r"(?!)"  # matches nothing
# A line break with indentation, comment or quotation signs: a name may be split there.
LINE_BREAK_RE = re.compile(r"[ \t]*[\r\n][\s#*/>|]*")
PRIVATE_FILE = r"hubspot[_-]sandbox\.ya?ml|crm[_-]context\.py$"
PRIVATE_CONTENT = r"hubspot[_-]sandbox\.ya?ml"
_PRO = r"(?:saf_pro\w*|support_agent_pro|pro_\w+)"
PRO_IMPORT_RE = re.compile(
    rf"^\s*(?:from\s+{_PRO}\b|import\s+(?:[\w.]+(?:\s+as\s+\w+)?\s*,\s*)*{_PRO}\b)",
    re.M,
)
ADAPTER_NAME_RE = re.compile(r"\bsaf[_-]adapter[_-](?!sdk\b)\w+", re.I)
# Concrete helpdesk names in core source code (ADR-012; ARCH-02 extends this).
HELPDESK_NAME_RE = re.compile(r"hubspot|osticket|api\.hubapi\.com|ai-bridge", re.I)
# The development package: no product package may use it, and it names no helpdesk or product,
# not even in tests, prompts and data.
TESTKIT = "testkit"
# Package names may use any run of "-", "_" and "." between the words.
TESTKIT_USE_RE = re.compile(r"\bsaf[-_.]+testkit\b", re.I)
TESTKIT_USE_SUFFIXES = frozenset({".py", ".pyi", ".pyw", ".yaml", ".yml"})
# The client that plays real sessions in tests; only the testkit needs it.
TEST_CLIENT_RE = re.compile(r"\bclaude[-_.]+agent[-_.]+sdk\b", re.I)
NEUTRAL_RE = re.compile(
    rf"{HELPDESK_NAME_RE.pattern}|hubapi|zammad|freescout|znuny"
    r"|(?<![a-z])(?:hub[\s._-]spot|os[\s._-]ticket|ai[\s._]bridge|hs_[a-z])"
    r"|\bsaf[_-]adapter[_-](?!sdk\b)\w",
    re.I,
)
ADAPTER_DIR_RE = re.compile(r"hubspot|osticket|^(?:saf-)?adapter-(?!sdk$)", re.I)
# The inline allow marker silences gitleaks for its whole line, so it may appear only in tests/.
ALLOW_MARKER = (
    "gitleaks" + ":allow"
)  # built in two parts so this file does not contain the marker itself


@dataclass(frozen=True)
class PrivateNames:
    """What only the private repositories say: names (regular expressions) and their licences."""

    pattern: str = NO_NAME
    licences: dict[str, tuple[str, tuple[str, ...]]] = field(default_factory=dict)
    required: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def finds(self, text: str, *more: str) -> bool:
        """Whether the text holds a private name or one of the patterns in ``more``, also when a
        line break splits the name."""
        wanted = re.compile("|".join((self.pattern, *more)), re.I)
        return any(wanted.search(t) for t in (text, LINE_BREAK_RE.sub(" ", text)))


def load_private_names(workspace: Path, report: Report) -> PrivateNames:
    """The names from the first sibling repository that has the file; none in a public checkout."""
    found = sorted(workspace.glob(f"*/{PRIVATE_NAMES_FILE}"))
    if not found:
        report.skipped.append(PRIVATE_NAMES_FILE)
        return PrivateNames()
    data = json.loads(read(found[0]))
    return PrivateNames(
        pattern="|".join(f"(?:{name})" for name in data["names"]) or NO_NAME,
        licences={k: (v["file"], tuple(v["markers"])) for k, v in data["licences"].items()},
        required={k: tuple(v) for k, v in data["required"].items()},
    )


@dataclass
class Report:
    errors: list[dict[str, str]] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def add(self, code: str, path: Path | str, message: str) -> None:
        self.errors.append({"code": code, "file": str(path), "message": message})

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checked": self.checked,
            "skipped": self.skipped,
            "errors": self.errors,
        }


def iter_files(root: Path, skip: frozenset[str] = SKIP_DIRS) -> Iterator[Path]:
    """All files under root, never descending into ``skip`` (e.g. a large .venv)."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip)
        for name in sorted(filenames):
            yield Path(dirpath) / name


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def read_text_file(path: Path) -> str | None:
    """Text of any file that looks like text (no NUL byte, not huge), whatever its suffix."""
    try:
        if path.stat().st_size > MAX_TEXT_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\0" in data:
        return None
    return data.decode("utf-8", errors="replace")


def read_any_size(path: Path) -> str:
    """Text of a file of any size, also in UTF-16 (with or without a byte order mark)."""
    data = path.read_bytes()
    if b"\0" not in data:
        return data.decode("utf-8", errors="replace")
    # Without the NUL bytes, names in Latin letters read the same in either byte order.
    return data.replace(b"\0", b"").decode("utf-8", errors="replace")


def check_allow_marker(repo: str, root: Path, report: Report) -> None:
    for path in iter_files(root):
        rel = path.relative_to(root)
        if rel.parts[0] == "tests":
            continue
        text = read_text_file(path)
        if text is not None and ALLOW_MARKER in text:
            report.add(
                "GITLEAKS_ALLOW_OUTSIDE_TESTS",
                f"{repo}/{rel.as_posix()}",
                "inline secret-scan allow marker is only permitted in tests/",
            )


def check_required(
    repo: str, root: Path, report: Report, private: PrivateNames = PrivateNames()
) -> None:
    for rel in REQUIRED_PATHS.get(repo) or private.required.get(repo, ()):
        if not (root / rel).exists():
            report.add("MISSING_REQUIRED_PATH", root / rel, f"{repo}: required path is missing")


def check_licence(
    repo: str, root: Path, report: Report, private: PrivateNames = PrivateNames()
) -> None:
    name, markers = {**private.licences, **LICENCES}[repo]
    path = root / name
    if not path.is_file():
        report.add("LICENSE_MISSING", path, f"{repo}: {name} is missing")
        return
    text = read(path)
    if not all(marker in text for marker in markers):
        report.add("LICENSE_MISMATCH", path, f"{repo}: expected {' / '.join(markers)}")


def _is_in_adapter_folder(rel: Path) -> bool:
    if rel.parts[0] != "packages" or len(rel.parts) <= 2:
        return False
    return ADAPTER_DIR_RE.search(rel.parts[1]) is not None


def _check_core_name(rel: Path, report: Report, private: PrivateNames) -> None:
    """What the name and the place of a file say."""
    if rel.suffix.lower() in PHP_SUFFIXES:
        report.add("GPL_PHP_LEAK_IN_CORE", rel, "PHP files belong to osticket-ai-bridge (GPL-2.0)")
    if private.finds(rel.name, PRIVATE_FILE):
        report.add(
            "PRIVATE_FIXTURE_IN_PUBLIC_REPO",
            rel,
            "internal file belongs to a private repository",
        )
    if _is_in_adapter_folder(rel):
        report.add(
            "ADAPTER_CODE_IN_CORE",
            rel,
            "adapters are plugins in their own repositories (ADR-012)",
        )


def _is_content_exempt(rel: Path) -> bool:
    return rel.parts[0] in CONTENT_EXEMPT_TOP or rel.as_posix() in CONTENT_EXEMPT_FILES


def _check_core_code(rel: Path, text: str, report: Report) -> None:
    top = rel.parts[0]
    in_package_src = top == "packages" and rel.parts[2:3] != ("tests",)
    may_name_adapters = top == "tests" or _is_content_exempt(rel)
    if not may_name_adapters and ADAPTER_NAME_RE.search(text):
        report.add(
            "ADAPTER_CODE_IN_CORE",
            rel,
            "core code names a concrete adapter plugin (ADR-012)",
        )
    if in_package_src and HELPDESK_NAME_RE.search(text):
        report.add(
            "ADAPTER_CODE_IN_CORE",
            rel,
            "core code names a concrete helpdesk system (ADR-012)",
        )
    if PRO_IMPORT_RE.search(text):
        report.add("PRO_IMPORT_IN_CORE", rel, "the core must never import the Pro packages")


def check_core(root: Path, report: Report, private: PrivateNames) -> None:
    for path in iter_files(root):
        rel = path.relative_to(root)
        _check_core_name(rel, report, private)
        text = read_text_file(path)
        if text is None:
            continue
        if not _is_content_exempt(rel) and re.search(PRIVATE_CONTENT, text, re.I):
            report.add("PRIVATE_FIXTURE_IN_PUBLIC_REPO", rel, "private config name in the core")
        if path.suffix.lower() == ".py":
            _check_core_code(rel, text, report)


def check_private_names(repo: str, root: Path, report: Report, private: PrivateNames) -> None:
    """No private name in any file of a public repository, documentation included."""
    if private.pattern == NO_NAME:
        return
    for path in iter_files(root):
        rel = path.relative_to(root).as_posix()
        if private.finds(f"{rel}\n{read_any_size(path)}"):
            report.add("PRIVATE_NAME_IN_PUBLIC_REPO", f"{repo}/{rel}", "a private name")


def check_testkit_is_neutral(
    root: Path, report: Report, private: PrivateNames = PrivateNames()
) -> None:
    """No helpdesk or product name in any file of the testkit: name, code, tests, prompts, data."""
    folder = root / "packages" / TESTKIT
    for path in iter_files(folder, SKIP_DIRS - {"dist"}):
        rel = path.relative_to(root)
        text = f"{path.relative_to(folder).as_posix()}\n{read_any_size(path)}"
        if NEUTRAL_RE.search(text) or private.finds(text):
            report.add("NAME_IN_TESTKIT", rel, "the testkit names no helpdesk system or product")


def declared_dependencies(path: Path) -> str:
    """Everything a ``pyproject.toml`` says without its comments; of the workspace root only what
    an installation gets, because its development group may hold the testkit."""
    data = tomllib.loads(read(path))
    if "workspace" in data.get("tool", {}).get("uv", {}):
        project = data.get("project", {})
        data = {k: project.get(k) for k in ("dependencies", "optional-dependencies")}
    return json.dumps(data)


def product_files(root: Path) -> Iterator[Path]:
    """Code and package settings of the product: every package but the testkit. Only the
    folder ``packages/<name>/tests`` holds tests; one inside ``src`` would be shipped."""
    yield root / "pyproject.toml"
    for path in iter_files(root / "packages"):
        parts = path.relative_to(root / "packages").parts
        if parts[0] != TESTKIT and parts[1:2] != ("tests",):
            yield path


def uses_testkit(path: Path) -> bool:
    if path.name == "pyproject.toml":
        return bool(TESTKIT_USE_RE.search(declared_dependencies(path)))
    is_checked = path.suffix.lower() in TESTKIT_USE_SUFFIXES or path.name == "setup.cfg"
    return is_checked and bool(TESTKIT_USE_RE.search(read(path)))


def check_product_without_testkit(root: Path, report: Report) -> None:
    for path in filter(uses_testkit, product_files(root)):
        report.add(
            "TESTKIT_IN_PRODUCT",
            path.relative_to(root),
            "the testkit is for development only: no product package may import or require it",
        )
    for path in product_files(root):
        if path.name == "pyproject.toml" and TEST_CLIENT_RE.search(declared_dependencies(path)):
            report.add(
                "TEST_CLIENT_IN_PRODUCT",
                path.relative_to(root),
                "claude-agent-sdk is for tests only: no product package may require it",
            )


def check_bridge(root: Path, report: Report) -> None:
    for path in iter_files(root):
        rel = path.relative_to(root)
        if path.suffix == ".py":
            report.add("PYTHON_IN_BRIDGE", rel, "the GPL-2.0 bridge contains no Python")
        if path.suffix == ".php" and PRO_IMPORT_RE.search(read(path)):
            report.add(
                "PRO_CODE_IN_BRIDGE", rel, "closed Pro modules must not appear in the bridge"
            )


def _siblings(workspace: Path, report: Report, private: PrivateNames) -> dict[str, Path]:
    """The other repositories in the same folder; one that is not there is reported as skipped."""
    names = [name for name in (*LICENCES, *private.licences) if name != CORE]
    report.skipped += [name for name in names if not (workspace / name).is_dir()]
    return {name: workspace / name for name in names if (workspace / name).is_dir()}


def check(root: Path, workspace: Path | None = None) -> Report:
    root = root.resolve()
    workspace = (workspace or root.parent).resolve()
    report = Report()
    private = load_private_names(workspace, report)
    repos = {CORE: root, **_siblings(workspace, report, private)}
    for name, path in repos.items():
        report.checked.append(name)
        check_required(name, path, report, private)
        check_licence(name, path, report, private)
        check_allow_marker(name, path, report)
        if name in LICENCES:
            check_private_names(name, path, report, private)
    check_core(root, report, private)
    check_testkit_is_neutral(root, report, private)
    check_product_without_testkit(root, report)
    if "osticket-ai-bridge" in repos:
        check_bridge(repos["osticket-ai-bridge"], report)
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument(
        "--workspace", type=Path, default=None, help="folder holding the sibling repositories"
    )
    parser.add_argument(
        "--need-private-names", action="store_true", help="without the private list: an error"
    )
    args = parser.parse_args(argv)
    report = check(args.root, args.workspace)
    if args.need_private_names and PRIVATE_NAMES_FILE in report.skipped:
        report.add("PRIVATE_NAMES_MISSING", PRIVATE_NAMES_FILE, "private names were not checked")
    print(json.dumps(report.as_dict(), indent=2))
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
