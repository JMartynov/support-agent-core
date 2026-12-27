"""Issue #111: a waiting time that is not known is "unknown", never 0."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from core_testkit import (
    REF,
    Harness,
    When,
    rule_based,
    status_event,
    ticket,
)
from saf_adapter_sdk import CanonicalAuditEvent, CanonicalTicketBundle
from saf_core.config import CoreSettings, PolicyFile
from saf_core.guardrails.sla_math import SlaInput, SlaRules, calculate_sla_and_rules
from saf_core.models import SlaFacts

UNKNOWN = (None, None)
STAGES = SlaRules(
    waiting_client_statuses=frozenset({"2"}),
    waiting_staff_statuses=frozenset({"1", "3"}),
    not_waiting_statuses=frozenset({"4"}),
)


def change(hours: float, old: str | None, new: str | None) -> dict[str, Any]:
    return {**status_event("t", 1, ("", ""), When(hours)), "old_value": old, "new_value": new}


def rules_of(**policy: list[str]) -> SlaRules:
    return CoreSettings(policy=PolicyFile.model_validate(policy)).sla_rules()


def waited(*changes: dict[str, Any], **given: Any) -> tuple[int | None, int | None]:
    """(staff, client) in minutes."""
    facts = facts_of(*changes, **given)
    return facts.waiting_staff_min, facts.waiting_client_min


def facts_of(
    *changes: dict[str, Any],
    rules: SlaRules = STAGES,
    created: float = -5,
    now: str | None = None,
) -> SlaFacts:
    """For a ticket that was created ``created`` hours before REF.
    ``now``: its current status, if that is not the last change."""
    status = now or (changes[-1]["new_value"] if changes else None) or "1"
    raw = ticket("t", "Synthetic", "It fails.", hours=created, status_ref=status)
    bundle = CanonicalTicketBundle.model_validate(
        {**raw, "updated_at": raw["created_at"], "version_token": "1"}
    )
    events = [
        CanonicalAuditEvent.model_validate({**c, "event_id": f"e{i}"})
        for i, c in enumerate(changes)
    ]
    return calculate_sla_and_rules(SlaInput(bundle, events, None, None, "", REF), rules)


# ------------------------------------------------------------------ what is known


def test_named_stages_are_counted() -> None:
    assert waited(change(-5, None, "1"), change(-3, "1", "2"), change(-1, "2", "4")) == (120, 120)


def test_zero_stays_zero_when_nobody_waited() -> None:
    assert waited(change(-5, None, "4")) == (0, 0)


def test_the_status_before_the_first_change_counts_from_the_creation() -> None:
    """A helpdesk may report changes only: the first one names the status before it."""
    assert waited(change(-1, "1", "2")) == (240, 60)


def test_a_change_within_a_minute_of_the_creation_leaves_no_gap() -> None:
    assert waited(change(-5 + 30 / 3600, None, "1")) == (299, 0)


@pytest.mark.parametrize("old", [None, ""])
def test_changes_without_an_old_value_are_counted(old: str | None) -> None:
    """An adapter that never reports old values: nothing contradicts the history, so it counts."""
    changes = [change(-5, old, "1"), change(-3, old, "2"), change(-1, old, "4")]
    assert waited(*changes) == (120, 120)


def test_short_stays_are_added_up_before_rounding() -> None:
    stays = [change(-5, None, "4")]
    for n in range(100):  # 59 seconds with the staff in every second minute
        start = -4 + n / 30
        stays += [change(start, "4", "1"), change(start + 59 / 3600, "1", "4")]
    assert waited(*stays) == (98, 0)


# ------------------------------------------------------------------ what is not known


@pytest.mark.parametrize(
    ("changes", "now"),
    [
        pytest.param([change(-5, None, "1"), change(-1, "2", "4")], "4", id="client stage lost"),
        pytest.param([change(-5, None, "4"), change(-1, "1", "2")], "2", id="staff stage lost"),
        pytest.param([change(-5, None, "4")], "1", id="the last change is lost"),
        pytest.param([change(-5, None, "1"), change(-1, "1", "4")], "2", id="lost after closing"),
    ],
)
def test_a_gap_in_the_history_is_unknown(changes: list[dict[str, Any]], now: str) -> None:
    """The old value or the current status shows that a change in between is missing."""
    assert waited(*changes, now=now) == UNKNOWN


def test_many_short_stays_in_an_unnamed_stage_add_up_to_unknown() -> None:
    stays = [change(-5, None, "1")]
    for n in range(3):
        stays += [change(-4 + n, "1", "9"), change(-4 + n + 30 / 3600, "9", "1")]
    assert waited(*stays) == UNKNOWN
    assert waited(*stays[:3]) == (299, 0)  # 30 seconds: less than the minute that is reported


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param([], id="no status history"),
        pytest.param([change(-5, None, "9")], id="a stage nobody named"),
        pytest.param([change(-5, None, "1"), change(-3, "1", "9")], id="now in an unnamed stage"),
        pytest.param(
            [change(-5, None, "9"), change(-3, "9", "1")], id="was in an unnamed stage before"
        ),
        pytest.param([change(-3, "9", "1")], id="created in an unnamed stage"),
        pytest.param([change(-3, None, "1")], id="the time after the creation is missing"),
        pytest.param([change(-5, None, "1"), change(-3, "1", None)], id="the status was emptied"),
    ],
)
def test_time_that_cannot_be_judged_makes_both_unknown(changes: list[dict[str, Any]]) -> None:
    assert waited(*changes) == UNKNOWN


def test_less_than_a_minute_in_an_unnamed_stage_changes_nothing() -> None:
    changes = [change(-5, None, "9"), change(-5 + 20 / 3600, "9", "1")]
    assert waited(*changes) == (299, 0)


def test_no_facts_are_not_zero_minutes() -> None:
    assert (SlaFacts().waiting_staff_min, SlaFacts().waiting_client_min) == UNKNOWN


# ------------------------------------------------------------------ the policy


def test_a_policy_without_the_new_list_stays_valid() -> None:
    rules = rules_of(waiting_staff_statuses=["1", "3"], waiting_client_statuses=["2"])
    assert rules.not_waiting_statuses == SlaRules().not_waiting_statuses
    assert waited(change(-5, None, "1"), rules=rules) == (300, 0)
    assert waited(change(-5, None, "1"), change(-4, "1", "4"), rules=rules) == UNKNOWN


def test_the_policy_names_the_stages_in_which_nobody_waits() -> None:
    rules = rules_of(waiting_staff_statuses=["1"], not_waiting_statuses=["4"])
    assert rules.not_waiting_statuses == {"4"}
    assert waited(change(-5, None, "1"), change(-4, "1", "4"), rules=rules) == (60, 0)


@pytest.mark.parametrize("word", ["open", "new", "pending"])
def test_words_that_do_not_say_who_has_to_act_are_unknown(word: str) -> None:
    assert waited(change(-5, None, word), rules=SlaRules()) == UNKNOWN


@pytest.mark.parametrize("word", ["closed", "resolved", "archived"])
def test_nobody_waits_in_a_finished_ticket(word: str) -> None:
    assert waited(change(-5, None, word), rules=SlaRules()) == (0, 0)


def test_a_waiting_list_wins_over_the_default_words() -> None:
    rules = rules_of(waiting_client_statuses=["resolved"])
    assert waited(change(-5, None, "resolved"), rules=rules) == (0, 300)


# ------------------------------------------------------------------ what the engineer reads

SAID = "Waiting time unknown"


def test_the_note_says_unknown_and_what_to_do(tmp_path: Path) -> None:
    body = "Connecting fails: querySrv ENOTFOUND"
    known = {"audit": [change(-2, None, "waiting_on_staff")]}
    tickets = [ticket("t_unknown", "No SRV", body), ticket("t_known", "No SRV", body, **known)]
    h = Harness(tmp_path, tickets, llm=rule_based())
    h.run("t_unknown")
    h.run("t_known")
    [unknown], [counted] = h.notes("t_unknown"), h.notes("t_known")
    assert "waiting_client_min=unknown, waiting_staff_min=unknown" in unknown
    assert SAID in unknown and "check by hand" in unknown
    assert "waiting_client_min=0, waiting_staff_min=120" in counted and SAID not in counted


def test_the_model_reads_unknown_and_not_null(tmp_path: Path) -> None:
    h = Harness(tmp_path, [ticket("t_unknown", "No SRV", "querySrv ENOTFOUND")], llm=rule_based())
    h.run("t_unknown")
    assert h.llm is not None
    prompts = " ".join(str(call) for call in h.llm.requests)
    assert '"waiting_staff_min":"unknown"' in prompts.replace(" ", "").replace("\\", "")


def test_the_creation_is_not_later_than_now() -> None:
    """Clocks differ: a ticket from the future has waited no minute."""
    late = change(0, None, "1")
    late["occurred_at"] = REF + timedelta(minutes=5)
    assert waited(late, created=5 / 60) == (0, 0)
