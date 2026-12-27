"""The same day in two tickets is no copied text. Found in the live demo: a hand-over note with
today's date was refused, because the note of another ticket had that date too."""

from __future__ import annotations

from datetime import UTC, datetime

from saf_mcp_server.other_tickets import LABEL, OtherTickets

OWN = "created_at: 2026-03-04T01:39:15Z"


def _seen(text: str) -> OtherTickets:
    tickets = OtherTickets()
    tickets.remember({"ticket_id": "other", "text": text})
    return tickets


def test_the_day_of_the_own_ticket_and_today_may_be_written() -> None:
    today = datetime.now(UTC).date().isoformat()
    tickets = _seen(f"No answer at least since 2026-03-04 09:12. Told on {today}.")
    note = f"No answer at least since 2026-03-04 01:39 UTC. Told on {today}."
    assert tickets.problem(note, "own", OWN) is None


def test_any_other_day_of_another_ticket_stays_refused() -> None:
    tickets = _seen("The contract ends on 2031-05-06.")
    assert tickets.problem("Your contract ends on 2031-05-06.", "own", OWN) == LABEL


def test_a_copied_sentence_with_the_same_day_stays_refused() -> None:
    text = "the red printer in room four stopped on 2026-03-04 after lunch"
    assert _seen(text).problem(f"We know that {text}.", "own", OWN) == LABEL
