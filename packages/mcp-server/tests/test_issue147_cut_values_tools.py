"""Issue #147: no tool result holds a part of a value when the connector cut the ticket."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import KNOWLEDGE, Harness, entry, ticket
from saf_adapter_sdk.fake_search import FakeSearchAdapter
from saf_adapter_sdk.trimming import _truncate
from saf_mcp_server import tools_search
from saf_mcp_server.auth import TicketSearchSection
from saf_mcp_server.server import build_server

FILL = "The import stops after some minutes. "
VALUES = {
    "card": "4111 1111 1111 1111",
    "iban": "DE89 3704 0044 0532 0130 00",
    "phone": "+49 30 1234 5678",
    "address": "jane.doe@" + "example.test",
    "token": "gh" + "p_" + "a1B2" * 9,
}
#: The first characters of each value. Nothing else in the ticket looks like them.
BEGINNINGS = {"card": "411", "iban": "DE8", "phone": "+49", "address": "jan", "token": "ghp"}
READS = (
    "read_ticket:messages",
    "read_ticket:history",
    "read_ticket:customer",
    "read_ticket:times",
)
OPEN = "read_ticket:stage"
#: The version, three pairs of a time and a keyed hash, a count and a check value.
TOKEN = re.compile(r"2(?:--?[0-9a-f]{1,12}\.(?:[0-9a-f]{12}|[0-9a-f]{8})){3}-\d{1,6}-[0-9a-f]{6}")


def _searchable(answer: dict[str, Any]) -> str:
    """The whole answer but ``since_token``. Its hashes are random on each computer, and about 1 of
    150 tokens holds "411" by chance. Its form is checked instead: it has no place for a text."""
    token = answer.get("since_token")
    assert token is None or TOKEN.fullmatch(token), token
    return str({name: value for name, value in answer.items() if name != "since_token"})


class CutHarness(Harness):
    """The adapter cuts the subject and the newest message after ``cut`` characters."""

    def __init__(self, tmp_path: Path, raw: dict[str, Any], known: bool) -> None:
        super().__init__(tmp_path, [raw])
        self.adapter = FakeSearchAdapter(tickets=[raw], knowledge=KNOWLEDGE)
        self.backend = self.laptop("cut", self.adapter)
        tools_search.enable(self.backend, TicketSearchSection(enabled=True))
        self.backend.chat_stages = {}
        self.server = build_server(self.backend)
        self.cuts = (0, 0)
        load = self.adapter.get_ticket_bundle

        async def cut(ticket_id: str) -> Any:
            whole = await load(ticket_id)
            *older, last = whole.entries
            last = last.model_copy(update={"body": _truncate(last.body, self.cuts[1])})
            change = {
                "subject": _truncate(whole.subject, self.cuts[0]),
                "entries": [*older, last],
                "untrimmed": whole if known else None,
            }
            return whole.model_copy(update=change)

        self.adapter.get_ticket_bundle = cut  # type: ignore[method-assign]


@pytest.mark.parametrize("known", [True, False], ids=["whole", "marker only"])
@pytest.mark.parametrize("kind", VALUES)
def test_no_tool_shows_a_part_of_a_cut_value(tmp_path: Path, kind: str, known: bool) -> None:
    value, beginning = VALUES[kind], BEGINNINGS[kind]
    subject, body = f"Import {value} stops", f"{FILL * 2}See {value} please. {FILL}"
    raw = ticket(
        "t1",
        subject,
        "Hello, the import stops.",
        entries=[entry("e2", "client", body, -1)],
    )
    harness = CutHarness(tmp_path, raw, known)
    harness.cuts = (len(subject) - 1, len(body) - 1)
    token = harness.ok(OPEN, {"ticket_id": "t1"})["since_token"]
    size = len(value)
    for part in sorted({3, 4, 5, 9, size // 2, size - 5, size - 2, size - 1, size, size + 1}):
        harness.cuts = (subject.index(value) + part, body.index(value) + part)
        answers = [harness.ok(name, {"ticket_id": "t1"}) for name in READS]
        answers += [harness.ok(OPEN, {"ticket_id": "t1"})]
        answers += [harness.ok(OPEN, {"ticket_id": "t1", "since": token})]
        answers += [harness.ok("find_tickets:found", {"text": "t1"})]
        assert not any(beginning in _searchable(a) for a in answers), (part, answers)
        assert "TRUNCATED" in str(answers[0])


def test_nothing_else_in_the_answers_is_random(tmp_path: Path) -> None:
    """Else the searches here could find the beginning of a value by chance."""
    raw = ticket("t1", "Import", FILL)
    harnesses = []
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        harnesses.append(CutHarness(tmp_path / name, raw, True))
        harnesses[-1].cuts = (999, 999)
    calls = [(name, {"ticket_id": "t1"}) for name in (*READS, OPEN)]
    for tool, args in [*calls, ("find_tickets:found", {"text": "t1"})]:
        one, other = (_searchable(harness.ok(tool, args)) for harness in harnesses)
        assert one == other, tool


def test_the_kind_of_a_masked_value_is_still_reported(tmp_path: Path) -> None:
    body = f"{FILL}See {VALUES['card']} please. {FILL}"
    harness = CutHarness(tmp_path, ticket("t1", "Import", body), True)
    harness.cuts = (99, len(body) - 20)
    assert harness.ok(READS[0], {"ticket_id": "t1"})["redaction_kinds"] == ["CARD"]


def test_the_kind_of_a_masked_value_in_a_cut_note_is_reported(tmp_path: Path) -> None:
    body = f"{FILL}See {VALUES['card']} please. {FILL}"
    raw = ticket("t1", "Import", FILL, entries=[entry("n1", "internal_note", body, -1)])
    harness = CutHarness(tmp_path, raw, True)
    harness.cuts = (99, len(body) - 20)
    assert harness.ok(READS[0], {"ticket_id": "t1"})["redaction_kinds"] == ["CARD"]


@pytest.mark.parametrize(
    "value",
    ["4111  1111  1111  1111", "4111\u00a01111\u00a01111\u00a01111", "4111 <b>1111</b> 1111 1111"],
)
def test_an_uncut_subject_with_unusual_spaces_is_masked(tmp_path: Path, value: str) -> None:
    harness = CutHarness(tmp_path, ticket("t1", f"Card {value}", FILL), True)
    harness.cuts = (999, 999)
    answers = [harness.ok(name, {"ticket_id": "t1"}) for name in (*READS, OPEN)]
    answers += [harness.ok("find_tickets:found", {"text": "t1"})]
    assert not any("1111" in _searchable(answer) for answer in answers)
    assert "[REDACTED:CARD]" in answers[0]["subject"]
    assert "[REDACTED:CARD]" in str(answers[-1])


def test_a_long_masked_value_does_not_move_the_end_of_an_excerpt_into_view(tmp_path: Path) -> None:
    lead = "mongodb" + "://bob:" + "x" * 1950 + "@h.example.test/x "
    body = lead.ljust(1990, "w") + " " + VALUES["card"] + FILL
    harness = CutHarness(tmp_path, ticket("t1", "Import", body), True)
    harness.cuts = (999, len(body))
    row = harness.ok("find_tickets:found", {"text": "t1"})
    assert "411" not in _searchable(row)
