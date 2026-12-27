"""The made-up tickets and articles that every emulator can start with.

An installed package holds its own copy (see ``pyproject.toml``). In a checkout the files in
``fixtures/`` are used, so there is only one source.
"""

from __future__ import annotations

from pathlib import Path

TICKETS = "generic_suite_v1.jsonl"
ARTICLES = "generic_knowledge_v1.jsonl"

_HERE = Path(__file__).resolve()


def sample_file(name: str) -> Path:
    """Where ``TICKETS`` or ``ARTICLES`` is on this computer."""
    if name not in (TICKETS, ARTICLES):
        raise ValueError(f"unknown sample file: {name}")
    installed = _HERE.parent / "sample_data" / name
    if installed.is_file():
        return installed
    return _HERE.parents[4] / "fixtures" / name
