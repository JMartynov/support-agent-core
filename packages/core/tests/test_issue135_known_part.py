"""Issue #135: the certain part of a waiting time whose total is not known."""

from __future__ import annotations

from typing import Any

import pytest
from saf_core.guardrails.sla_math import sla_note_lines
from test_issue111_unknown_waiting_time import change, facts_of

FIVE_MIN = 5 / 60


def least(*changes: dict[str, Any], now: str | None = None) -> tuple[int | None, int | None]:
    """(staff, client) in minutes; the totals are not known."""
    facts = facts_of(*changes, now=now)
    assert (facts.waiting_staff_min, facts.waiting_client_min) == (None, None)
    return facts.waiting_staff_at_least_min, facts.waiting_client_at_least_min


def test_an_unnamed_stage_leaves_the_rest_certain() -> None:
    changes = [change(-5, None, "1"), change(-FIVE_MIN, "1", "9")]
    assert least(*changes) == (295, None)
    line, *more = sla_note_lines(facts_of(*changes))
    assert "waiting_client_min=unknown, waiting_staff_min=unknown (at least 295)," in line
    assert more and "unknown" in more[0]


def test_the_last_stay_counts_until_now() -> None:
    assert least(change(-5, None, "9"), change(-3, "9", "1")) == (180, None)


def test_a_stay_that_the_next_change_contradicts_does_not_count() -> None:
    lost = [change(-5, None, "1"), change(-3, "2", "1"), change(-2, "1", "4")]
    assert least(*lost) == (60, None)
    assert least(change(-5, None, "4"), change(-3, "4", "1"), now="2") == (None, None)


@pytest.mark.parametrize("old", [None, ""])
def test_without_old_values_nothing_is_certain(old: str | None) -> None:
    changes = [change(-5, old, "1"), change(-3, old, "9"), change(-1, old, "2")]
    assert least(*changes) == (None, None)


def test_no_history_is_only_unknown() -> None:
    assert least() == (None, None)
    assert "at least" not in sla_note_lines(facts_of())[0]


def test_a_known_total_has_no_lower_limit() -> None:
    facts = facts_of(change(-5, None, "1"), change(-3, "1", "4"))
    assert (facts.waiting_staff_min, facts.waiting_staff_at_least_min) == (120, None)
