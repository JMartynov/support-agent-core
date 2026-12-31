"""docs/errors.md explains every code that a tool can answer with."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_each_code_is_explained() -> None:
    source = "\n".join(
        path.read_text(encoding="utf-8")
        for folder in ("packages/mcp-server/src", "packages/core/src/saf_core/gateway")
        for path in (ROOT / folder).rglob("*.py")
    )
    codes = set(re.findall(r'tool_error\(\s*"([A-Z_]+)"', source))
    codes |= set(re.findall(r'^    code = "([A-Z_]+)"', source, re.M))
    guide = (ROOT / "docs/errors.md").read_text(encoding="utf-8")

    assert len(codes) > 30
    assert sorted(code for code in codes if f"`{code}`" not in guide) == []
