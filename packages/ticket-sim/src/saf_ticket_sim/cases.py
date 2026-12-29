"""Reading fixture cases (JSONL fixture format). Only the fields the harness needs are read."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SimCase:
    case_id: str
    thread_count: int
    fault_injection: str | None
    expect: dict[str, Any]
    audit_events: list[dict[str, Any]] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)  # bodies that must never reach the logs


def load_cases(path: Path) -> list[SimCase]:
    cases: list[SimCase] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
            ticket = raw["ticket"]
            thread = raw.get("thread") or []
            cases.append(
                SimCase(
                    case_id=str(raw["case_id"]),
                    thread_count=len(thread),
                    fault_injection=raw.get("fault_injection"),
                    expect=dict(raw.get("expect") or {}),
                    audit_events=list(raw.get("audit_events") or []),
                    texts=[str(ticket.get("body", ""))] + [str(e.get("body", "")) for e in thread],
                )
            )
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ValueError(f"{path.name}:{number}: not a fixture case ({exc})") from exc
    return cases
