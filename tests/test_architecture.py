"""Core architecture tests ARCH-01 ... ARCH-03 (ADR-012): the core knows no adapter.

ARCH-04 ... ARCH-08 need the core start-up path and are tested in ``packages/core``.
"""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / "packages"
CORE_PACKAGES = (
    "adapter-sdk",
    "storage-sqlite",
    "core",
    "mcp-server",
    "evals",
    "ticket-sim",
    "testkit",
    "setup",
)
PLUGIN_IMPORT = re.compile(r"^saf_adapter_(?!sdk$)\w+")
HELPDESK_NAMES = re.compile(r"hubspot|osticket|hubapi|ai-bridge|zammad|freescout|znuny", re.I)


def _sources(package: str) -> list[Path]:
    src = PACKAGES / package / "src"
    return sorted(src.rglob("*.py")) if src.is_dir() else []


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module.split(".")[0])
        elif (
            isinstance(node, ast.Call)
            and getattr(node.func, "attr", "") == "import_module"
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            found.add(str(node.args[0].value).split(".")[0])
    return found


@pytest.mark.parametrize("package", CORE_PACKAGES)
def test_arch_01_no_plugin_imports(package: str) -> None:
    bad = {
        f"{p.relative_to(ROOT)}: {name}"
        for p in _sources(package)
        for name in _imports(p)
        if PLUGIN_IMPORT.match(name)
    }
    assert not bad, sorted(bad)


@pytest.mark.parametrize("package", CORE_PACKAGES)
def test_arch_02_no_helpdesk_names(package: str) -> None:
    files = _sources(package) + sorted((PACKAGES / package / "src").rglob("*.sql"))
    bad = [
        f"{p.relative_to(ROOT)}:{n}"
        for p in files
        for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
        if HELPDESK_NAMES.search(line)
    ]
    assert not bad, bad


SHARED = ("skills", "fixtures", "examples", "schemas")
#: Names that carried the concept of one platform or of one sales process.
#: "departments?" is the English word in a pattern for replies, not a name.
OLD_CONCEPTS = re.compile(
    r"\b(?:departments?_ref|departments(?!\?)|department_transfer|topic_ref|sla_plans|company_ref"
    r"|company_known|open_deal_(?:refs|count)|discovery_call_candidate|(?:supports_)?customer_graph"
    r"|supports_sidebar_card_ui|supports_template_search_api|acl_model)\b|[\"'](?:faq|canned)[\"']"
)


def _shared() -> list[Path]:
    return sorted(p for name in SHARED for p in (ROOT / name).rglob("*") if p.is_file())


def _old_concepts(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [f"{path.name}:{n}" for n, line in enumerate(lines, 1) if OLD_CONCEPTS.search(line)]


def test_arch_02_no_helpdesk_names_in_shared_files() -> None:
    files = _shared()
    assert files
    assert not [p for p in files if HELPDESK_NAMES.search(p.read_text(encoding="utf-8"))]


def test_arch_02_no_platform_concepts_in_names() -> None:
    sources = [p for package in CORE_PACKAGES for p in _sources(package)]
    refused = PACKAGES / "adapter-sdk/src/saf_adapter_sdk/models.py"  # lists the old names
    bad = [hit for p in {*sources, *_shared()} - {refused} for hit in _old_concepts(p)]
    assert not bad, sorted(bad)


def test_arch_02_the_interface_uses_the_new_names() -> None:
    from saf_adapter_sdk import models

    listed = {old for old, _ in (*models.RENAMED_FIELDS, *models.RENAMED_FACTS)}
    text = (PACKAGES / "adapter-sdk/src/saf_adapter_sdk/models.py").read_text(encoding="utf-8")
    rest = text[text.index("def refuse_old_names") :]
    assert not OLD_CONCEPTS.search(rest) and "department_ref" in listed


def test_arch_02_catches_an_old_concept(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(
        "department_ref = 1\nkind = 'faq'\ndepartment = 2\n"
        "departments = []\nWORDS = r'teams?|departments?'\n",
        encoding="utf-8",
    )
    assert _old_concepts(probe) == ["probe.py:1", "probe.py:2", "probe.py:4"]


@pytest.mark.parametrize("package", CORE_PACKAGES)
def test_arch_03_no_plugin_dependency(package: str) -> None:
    data = tomllib.loads((PACKAGES / package / "pyproject.toml").read_text(encoding="utf-8"))
    deps = list(data["project"].get("dependencies", []))
    names = [re.split(r"[<>=!~\[; ]", d, maxsplit=1)[0].lower().replace("_", "-") for d in deps]
    bad = [n for n in names if n.startswith("saf-adapter-") and n != "saf-adapter-sdk"]
    assert not bad, bad
    entry_points = data["project"].get("entry-points", {})
    assert "saf.adapters" not in entry_points, "the core must not register adapters itself"


def test_arch_checks_catch_a_plugin_import(tmp_path: Path) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import saf_adapter_example\nfrom saf_adapter_sdk import x\n", encoding="utf-8"
    )
    assert {n for n in _imports(probe) if PLUGIN_IMPORT.match(n)} == {"saf_adapter_example"}
