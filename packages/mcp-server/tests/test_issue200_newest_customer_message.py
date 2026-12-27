"""Issue #200: the first view of a ticket always shows the newest message of the customer."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, Harness, as_json, entry, kb, ticket
from saf_adapter_sdk import estimate_tokens
from saf_mcp_server import tools_read
from saf_mcp_server.server import build_server

VIEW, HISTORY = "read_ticket:messages", "read_ticket:history"
LATIN = "The viewer shows an error when I open it. "
CYRILLIC = "Программа показывает ошибку при открытии. "
EMOJI = "\U0001f600 "
DENSE = LATIN * 5
JAPANESE = "プログラムを開くとエラーが表示されます。"


def _ticket(body: str, *later: dict[str, Any]) -> dict[str, Any]:
    newest = entry("customer", "client", body, -10)
    return ticket("t1", "Question", "First message.", hours=-20, entries=[newest, *later])


def _notes(count: int, body: str = "Internal remark") -> list[dict[str, Any]]:
    return [entry(f"n{i:02}", "internal_note", f"{body} {i}", -9 + i * 0.01) for i in range(count)]


def _shown(result: dict[str, Any], entry_id: str = "customer") -> str | None:
    found = [e["text"] for e in result["entries"] if e["entry_id"] == entry_id]
    return str(found[0]) if found else None


CASES = {
    "8_notes": (_ticket(LATIN, *_notes(8)), 10),
    "20_notes": (_ticket(LATIN, *_notes(20)), 22),
    "long_latin": (_ticket(LATIN * 150), 2),
    "cyrillic_1700": (_ticket(CYRILLIC * 40), 2),
    "long_cyrillic": (_ticket(CYRILLIC * 150), 2),
    "emoji": (_ticket(EMOJI * 1000), 2),
    "cyrillic_and_notes": (_ticket(CYRILLIC * 40, *_notes(8, CYRILLIC * 10)), 10),
    # The adapter's own cut protects the newest message of either side, here the staff reply.
    "long_staff_reply": (_ticket(LATIN * 3, entry("s1", "staff", LATIN * 200, -5)), 3),
}


@pytest.mark.parametrize("name", CASES)
def test_the_newest_customer_message_is_in_the_first_view(tmp_path: Path, name: str) -> None:
    raw, total = CASES[name]
    view = Harness(tmp_path, [raw]).ok(VIEW, {"ticket_id": "t1"})
    text = _shown(view)
    body = str(raw["entries"][1]["body"])
    assert text is not None and body[:100].strip() in text
    if len(body) > 1200:
        assert "characters omitted]" in text  # marked as shortened
    assert view["older_entries_omitted"] == total - len(view["entries"])
    times = [e["created_at"] for e in view["entries"]]
    assert times == sorted(times) and len(times) <= 8
    assert estimate_tokens(as_json(view)) <= 2000


@pytest.mark.parametrize("note", ["Remark", LATIN * 20, CYRILLIC * 30], ids=["short", "long", "ru"])
@pytest.mark.parametrize("answer", ["We answered: install version 5.", CYRILLIC * 40])
def test_an_answered_question_never_looks_unanswered(
    tmp_path: Path, note: str, answer: str
) -> None:
    """The staff reply after the customer's message stays too; notes are left out before it."""
    raw = _ticket(LATIN, entry("s1", "staff", answer, -9.5), *_notes(9, note))
    view = Harness(tmp_path, [raw]).ok(VIEW, {"ticket_id": "t1"})
    ids = [e["entry_id"] for e in view["entries"]]
    assert {"customer", "s1"} <= set(ids) and len(ids) <= 8
    assert view["older_entries_omitted"] == 12 - len(ids)


def test_an_automatic_mail_does_not_hide_the_customer_message(tmp_path: Path) -> None:
    absence = {**entry("auto", "client", "I am out of office.", -9.5), "is_auto_reply": True}
    raw = _ticket(LATIN, absence, *_notes(8))
    view = Harness(tmp_path, [raw]).ok(VIEW, {"ticket_id": "t1"})
    assert _shown(view) is not None


def test_only_automatic_mails_are_better_than_nothing(tmp_path: Path) -> None:
    raw = _ticket("I am out of office.", *_notes(8))
    for message in raw["entries"][:2]:
        message["is_auto_reply"] = True
    assert _shown(Harness(tmp_path, [raw]).ok(VIEW, {"ticket_id": "t1"})) is not None


def test_the_number_of_omitted_characters_is_never_too_small(tmp_path: Path) -> None:
    raw = _ticket(LATIN * 500, entry("s1", "staff", LATIN * 200, -5))
    text = _shown(Harness(tmp_path, [raw]).ok(VIEW, {"ticket_id": "t1"}))
    assert text is not None and re.search(r"\[cut: at least \d+ characters omitted\]", text)
    exact = _shown(Harness(tmp_path, [_ticket(LATIN * 40)]).ok(VIEW, {"ticket_id": "t1"}))
    assert exact is not None and re.search(r"\[cut: \d+ characters omitted\]", exact)


def test_the_view_says_that_customer_messages_were_left_out(tmp_path: Path) -> None:
    h = Harness(tmp_path, [_ticket(LATIN, *_notes(20)), CLEAN])
    assert h.ok(VIEW, {"ticket_id": "t1"})["customer_messages_omitted"] == 1  # the first one
    assert h.ok(VIEW, {"ticket_id": "t_clean"})["customer_messages_omitted"] == 0


def test_texts_are_shortened_before_entries_are_left_out(tmp_path: Path) -> None:
    raw = _ticket(LATIN * 20, *_notes(6, LATIN * 20))
    view = Harness(tmp_path, [raw]).ok(VIEW, {"ticket_id": "t1"})
    ids = [e["entry_id"] for e in view["entries"]]
    assert ids[-7:] == ["customer", *(f"n{i:02}" for i in range(6))]


@pytest.fixture
def small_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Since #206 ten shortened messages always fit; leaving some out is the last resort."""
    monkeypatch.setattr(tools_read, "MAX_OUTPUT_TOKENS", 700)


@pytest.mark.usefixtures("small_limit")
def test_a_long_history_page_keeps_the_newest_customer_message(tmp_path: Path) -> None:
    raw = _ticket(DENSE, *_notes(8, DENSE))
    h = Harness(tmp_path, [raw])
    page = h.ok(HISTORY, {"ticket_id": "t1"})
    assert _shown(page) is not None and page["entries_omitted"] > 0
    assert estimate_tokens(as_json(page)) <= 700


@pytest.mark.usefixtures("small_limit")
def test_the_news_of_the_chat_keep_the_newest_customer_message(tmp_path: Path) -> None:
    before = ticket("t1", "Question", "First message.", hours=-20)
    args: dict[str, Any] = {"ticket_id": "t1"}
    for raw in (before, _ticket(DENSE, *_notes(8, DENSE))):
        h = Harness(tmp_path, [raw])
        h.backend.chat_stages = {}
        brief = h.ok("read_ticket:stage", args, build_server(h.backend))
        args["since"] = brief["since_token"]
    ids = [e["entry_id"] for e in brief["new_entries"]]
    assert "customer" in ids and brief["changes_omitted"] > 0


def test_a_long_article_is_shortened_and_not_left_out(tmp_path: Path) -> None:
    article = kb("kb_ja", "Viewer error", JAPANESE * 80)
    h = Harness(tmp_path, [CLEAN], knowledge=[article])
    found = h.ok("search_knowledge", {"query": "viewer error"})
    assert [r["kb_id"] for r in found["results"]] == ["kb_ja"]


def test_the_rules_read_what_the_view_leaves_out(tmp_path: Path) -> None:
    """A stop topic in an old message still brings in a person, also when no view shows it."""
    old = entry("old", "client", "I want a refund for my licence.", -15)
    raw = _ticket(LATIN * 3, *_notes(8), entry("s1", "staff", LATIN * 200, -5))
    raw["entries"].insert(1, old)
    h = Harness(tmp_path, [raw])
    view = h.ok(VIEW, {"ticket_id": "t1"})
    assert _shown(view, "old") is None and "refund" not in as_json(view).lower()
    report = h.ok("read_ticket:times", {"ticket_id": "t1"})
    assert "billing_refund" in report["stop_topics"]
    proposal = {"triage": {"topic": "general", "summary": "A question about the viewer."}}
    args = {"ticket_id": "t1", "correlation_id": view["correlation_id"], "content": proposal}
    assert h.ok("write_note:draft", args)["status"] == "HITL_PAUSE"
