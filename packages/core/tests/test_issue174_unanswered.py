"""Issue #174: since when the customer's last messages have no public answer."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from saf_adapter_sdk import CanonicalTicketBundle
from saf_core.guardrails.sla_math import (
    WAITING_UNKNOWN,
    SlaInput,
    SlaRules,
    calculate_sla_and_rules,
    sla_note_lines,
)
from saf_core.models import SlaFacts

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
Message = tuple[str, int, bool | None]


def entry(number: int, message: Message) -> dict[str, Any]:
    kind, minutes_ago, automatic = message
    return {
        "entry_id": f"e{number}",
        "kind": kind,
        "body": "Text.",
        "created_at": NOW - timedelta(minutes=minutes_ago),
        "is_auto_reply": automatic,
    }


def bundle(*messages: Message, **extra: Any) -> CanonicalTicketBundle:
    values = {
        "ticket_id": "t1",
        "subject": "Export",
        "status_ref": "open",
        "created_at": NOW - timedelta(days=9),
        "updated_at": NOW,
        "version_token": "v1",
        "entries": [entry(n, m) for n, m in enumerate(messages)],
    }
    return CanonicalTicketBundle.model_validate({**values, **extra})


def facts(ticket: CanonicalTicketBundle) -> SlaFacts:
    data = SlaInput(ticket, [], None, None, "", NOW)
    return calculate_sla_and_rules(data, SlaRules())


def result(ticket: CanonicalTicketBundle) -> tuple[str, int | None]:
    found = facts(ticket)
    if found.unanswered_min is None:
        assert found.unanswered_since is None
    else:
        assert found.unanswered_since == NOW - timedelta(minutes=found.unanswered_min)
    return found.last_customer_message, found.unanswered_min


NEW = ("client", 90, False)


@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        ([NEW], ("unanswered", 90)),  # a new ticket
        ([("client", 90, None)], ("unanswered", 90)),
        ([NEW, ("staff", 30, False)], ("answered", None)),
        ([NEW, ("staff", 60, False), ("client", 20, False)], ("unanswered", 20)),
        # the wait begins with the first message without an answer
        ([NEW, ("client", 20, False)], ("unanswered", 90)),
        (
            [NEW, ("staff", 60, False), ("client", 40, False), ("client", 20, False)],
            ("unanswered", 40),
        ),
        # machines neither ask nor answer
        ([NEW, ("staff", 89, True)], ("unanswered", 90)),
        # it looks automatic, but a customer may write through a mailing list
        ([NEW, ("staff", 30, False), ("client", 20, True)], ("unknown", None)),
        ([NEW, ("client", 60, True), ("staff", 30, False)], ("answered", None)),
        (
            [NEW, ("staff", 30, False), ("client", 25, True), ("client", 20, False)],
            ("unanswered", 20),
        ),
        (
            [NEW, ("staff", 30, False), ("client", 20, True), ("staff", 10, False)],
            ("answered", None),
        ),
        ([NEW, ("staff", 30, False), ("client", 20, True), ("staff", 10, True)], ("unknown", None)),
        ([("client", 95, True), NEW], ("unanswered", 90)),
        # a note is no answer
        ([NEW, ("internal_note", 10, None)], ("unanswered", 90)),
        # it may be an automatic acknowledgement
        ([NEW, ("staff", 89, None)], ("unknown", None)),
        ([NEW, ("staff", 60, None), ("staff", 30, False)], ("answered", None)),
        ([NEW, ("staff", 89, None), ("client", 20, False)], ("unanswered", 20)),
        ([("staff", 30, False)], ("answered", None)),
        ([], ("unknown", None)),
        ([("client", 95, True)], ("unknown", None)),
        ([("internal_note", 95, None)], ("unknown", None)),
        # the order of the entries does not matter
        ([("staff", 30, False), NEW], ("answered", None)),
        # at the same time: nobody can tell which one was first
        ([NEW, ("staff", 90, False)], ("unknown", None)),
        # a clock that is ahead
        ([("client", -5, False)], ("unknown", None)),
    ],
)
def test_what_the_messages_prove(messages: list[Message], expected: tuple[str, int | None]) -> None:
    assert result(bundle(*messages)) == expected


def test_messages_left_out() -> None:
    """The first message without an answer may be one of them."""
    assert result(bundle(NEW, older_entries_omitted=3)) == ("unknown", None)
    answered = [("staff", 200, False), NEW]
    assert result(bundle(*answered, older_entries_omitted=3)) == ("unanswered", 90)
    done = [NEW, ("staff", 30, False)]
    assert result(bundle(*done, older_entries_omitted=3)) == ("answered", None)


@pytest.mark.parametrize(
    "messages", [[("client", 90, False)], [("client", 90, False), ("staff", 60, False)]]
)
def test_a_part_that_was_not_read_leaves_it_open(messages: list[Message]) -> None:
    """Connector issue #51: the customer may have written, or got an answer, in that part."""
    assert result(bundle(*messages))[0] != "unknown"
    assert result(bundle(*messages, is_source_incomplete=True)) == ("unknown", None)


def test_the_whole_history_is_read_when_the_adapter_kept_it() -> None:
    whole = bundle(("client", 300, False), NEW)
    cut = bundle(NEW, older_entries_omitted=1, untrimmed=whole)
    assert result(cut) == ("unanswered", 300)


def test_a_merged_ticket_is_answered_elsewhere() -> None:
    merged = [{"ticket_id": "t2", "relation": "merged_into"}]
    assert result(bundle(NEW, related=merged)) == ("unknown", None)
    kept = [{"ticket_id": "t2", "relation": "merged_from"}]
    assert result(bundle(NEW, related=kept)) == ("unanswered", 90)


def test_a_hidden_ticket_may_hold_the_answer() -> None:
    assert result(bundle(NEW, related_omitted=1)) == ("unknown", None)
    assert result(bundle(NEW, related_omitted=1, is_merge_known=True)) == ("unanswered", 90)


def test_the_waiting_minutes_stay_unknown() -> None:
    """The new value does not replace them, and never makes them 0 (issue #111)."""
    found = facts(bundle(NEW))
    assert found.waiting_staff_min is None and found.waiting_client_min is None


def test_the_note_says_since_when() -> None:
    lines = sla_note_lines(facts(bundle(NEW)))
    assert (
        "Customer message without a public reply at least since 2026-06-01 10:30 UTC (90 min)."
        in lines
    )
    assert WAITING_UNKNOWN in lines
    for other in (bundle(NEW, ("staff", 30, False)), bundle(NEW, ("staff", 89, None))):
        assert not any("without a public reply" in line for line in sla_note_lines(facts(other)))
