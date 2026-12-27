"""Issue #58 in Mode B: a text that cannot be checked in time goes to a person."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import Harness, settings, ticket
from saf_core.guardrails import text_rules

#: Exponential on a run of "a"; accepted at load.
SLOW = r"(?:a|aa)+!"


@pytest.fixture(autouse=True)
def _short_limit(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    scanner = text_rules._Scanner()
    monkeypatch.setattr(text_rules, "_SCANNER", scanner)
    monkeypatch.setattr(text_rules, "TIME_LIMIT_SEC", 1.0)
    yield
    scanner.close()


@pytest.mark.parametrize(
    "policy",
    [{"topic_keywords": {"general": [SLOW]}}, {"field_patterns": {"slow": SLOW}}],
    ids=["topic", "field"],
)
def test_a_slow_tenant_pattern_pauses_the_note(tmp_path: Path, policy: dict[str, Any]) -> None:
    tickets = [ticket("t1", "Question", "a" * 60), ticket("t2", "Question", "How does it work?")]
    harness = Harness(tmp_path, tickets, core=settings(policy=policy))
    proposal = {"triage": {"topic": "general", "summary": "A general question."}}
    results = {}
    for ticket_id in ("t1", "t2"):
        bundle = harness.ok("read_ticket:messages", {"ticket_id": ticket_id})
        args = {
            "ticket_id": ticket_id,
            "correlation_id": bundle["correlation_id"],
            "content": proposal,
        }
        results[ticket_id] = harness.ok("write_note:draft", args)
    assert results["t1"]["status"] == "HITL_PAUSE"
    assert text_rules.TEXT_RULE_LIMIT in results["t1"]["reasons"]
    assert results["t2"]["status"] == "WRITTEN"
    report = harness.ok("read_ticket:times", {"ticket_id": "t1"})
    assert text_rules.TEXT_RULE_LIMIT in report["stop_topics"]
