"""A capability that every connector must state has an effect, or is named as unused."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from saf_adapter_sdk.capabilities import UNUSED_CAPABILITIES, AdapterCapabilities

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = ROOT / "docs" / "adapter-interface.md"
#: The interface with its fakes and its conformance suite is not a program that acts on them.
INTERFACE = "adapter-sdk"
#: How the programs name the object: ``caps``, ``session.caps``, ``await x.get_capabilities()``.
HOLDER = re.compile(r"(?:^|\.)(?:caps|capabilities|get_capabilities\(\))$")


def _read_in(path: Path) -> set[str]:
    """The attributes that this file reads from the capabilities."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Load)
        and HOLDER.search(ast.unparse(node.value))
    }


def _used() -> set[str]:
    sources = [
        path
        for package in (ROOT / "packages").iterdir()
        if package.name != INTERFACE
        for path in (package / "src").rglob("*.py")
    ]
    return {name for path in sources for name in _read_in(path)}


def test_each_capability_is_used_or_named_as_unused() -> None:
    assert set(AdapterCapabilities.model_fields) - _used() == UNUSED_CAPABILITIES


def test_the_document_marks_the_unused_capabilities() -> None:
    rows = re.findall(r"^\| `(\w+)` \|.*\*\*Not used", DOCUMENT.read_text(encoding="utf-8"), re.M)
    assert set(rows) == UNUSED_CAPABILITIES
