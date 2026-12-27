"""``calculate_sla_and_rules`` says before anything is written that no reply is possible: a reason
code, never the secret or the customer's words."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, KNOWLEDGE, REFUND, Harness
from saf_adapter_sdk import TransientNetworkError
from saf_adapter_sdk.fake_adapter import FakeAdapter
from test_h07_reply_tools import INJECTIONS, ReplyHarness

SECRET = "mongodb://sam:FAKE_Leaf_42@db.example.com/shop"  # noqa: S105 - made up


def saying(body: str) -> dict[str, Any]:
    return {**CLEAN, "entries": [{**CLEAN["entries"][0], "body": body}]}


def report(h: Harness, ticket_id: str = "t_clean") -> dict[str, Any]:
    return dict(h.ok("read_ticket:times", {"ticket_id": ticket_id}))


def test_a_pasted_credential_is_named_without_the_secret(tmp_path: Path) -> None:
    h = ReplyHarness(tmp_path, [saying(f"{CLEAN['entries'][0]['body']} {SECRET}")])
    out = report(h)
    assert out["reply_stops"] == ["credential_pasted"]
    assert "FAKE_Leaf_42" not in str(out) and "db.example.com" not in str(out)
    # The rule itself stays: whatever the text is, the reply is refused.
    done = h.prepare("t_clean")
    assert (done["status"], done["reasons"]) == ("HANDED_OVER", ["credential_pasted"])


@pytest.mark.parametrize(
    ("tickets", "ticket_id"),
    [([REFUND], "t_refund"), ([saying(INJECTIONS[0])], "t_clean")],
)
def test_the_same_reasons_as_the_refused_reply(
    tmp_path: Path, tickets: list[dict[str, Any]], ticket_id: str
) -> None:
    h = ReplyHarness(tmp_path, tickets)
    stops = report(h, ticket_id)["reply_stops"]
    assert stops and stops == h.prepare(ticket_id)["reasons"]


def test_an_ordinary_ticket_has_none_and_nothing_is_recorded(tmp_path: Path) -> None:
    h = ReplyHarness(tmp_path, [CLEAN, REFUND])
    assert report(h)["reply_stops"] == []
    report(h, "t_refund")
    assert h.notes("t_refund") == [] and h.adapter.reply_posts == 0
    assert h.ok("read_ticket:replies", {"ticket_id": "t_refund"})["replies"] == []


def test_switched_off_replies_are_named(tmp_path: Path) -> None:
    h = ReplyHarness(tmp_path, [CLEAN])
    h.switch.write_text("tenants: {}\n", encoding="utf-8")
    assert report(h)["reply_stops"] == ["customer_replies_off"]


def test_without_the_capability_it_is_named(tmp_path: Path) -> None:
    h = ReplyHarness(tmp_path, [CLEAN], FakeAdapter(tickets=[CLEAN], knowledge=KNOWLEDGE))
    assert report(h)["reply_stops"] == ["adapter_has_no_customer_replies"]


@pytest.mark.parametrize(
    "error", [TransientNetworkError("no answer"), sqlite3.OperationalError("database is locked")]
)
def test_a_failed_check_is_unknown_and_the_report_still_comes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    h = ReplyHarness(tmp_path, [CLEAN])

    async def fails(*_: object) -> None:
        raise error

    monkeypatch.setattr(h.adapter, "get_reply_context", fails)
    assert report(h)["reply_stops"] is None


def test_without_customer_replies_there_is_nothing_to_say(tmp_path: Path) -> None:
    assert report(Harness(tmp_path, [CLEAN]))["reply_stops"] is None
