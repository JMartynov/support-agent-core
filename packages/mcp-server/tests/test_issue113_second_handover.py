"""Issue #113: a later hand-over with new facts is stored and names the earlier one."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import CLEAN, REF, TENANT, Harness, entry, run_sync, settings, ticket
from saf_core import SafConfig
from saf_core.config import KillSwitch
from saf_mcp_server import server
from saf_mcp_server.auth import McpConfigError, load_mcp_section
from saf_mcp_server.server import build_server
from saf_mcp_server.tools_handover import (
    BLOCKED_STEP,
    LIMIT_STEP,
    MAX_PER_TICKET,
    NO_SUMMARY,
    OPEN_STEP,
    PART_STEP,
    READ_FIRST,
    SAME_STEP,
)

TOOL = "write_note:handover"
FIRST = "The SRV lookup fails."
SECOND = "The SRV record is missing. The customer uses a proxy."


def hand_over(h: Harness, summary: str = "", server: Any = None, **other: Any) -> dict[str, Any]:
    draft = {"summary": summary, **other}
    reason = draft.pop("reason", "HITL_PAUSE")
    args = {"ticket_id": "t_clean", "reason": reason, "content": draft}
    return h.ok(TOOL, args, server)


def harness(tmp_path: Path, **extra: Any) -> Harness:
    return Harness(tmp_path, [ticket("t_clean", CLEAN["subject"], "SRV lookup fails.")], **extra)


def new_message(h: Harness, n: int = 0) -> None:
    raw = h.adapter._ticket("t_clean")
    raw.entries.append(entry(f"c{n}", "client", f"Any news? {n}", -1 + n / 100))


class WithoutMarkers:
    """An adapter without the optional list of note markers."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        if name == "list_note_correlation_ids":
            raise AttributeError(name)
        return getattr(self._inner, name)


def test_new_facts_are_stored_in_a_note_that_names_the_earlier_one(tmp_path: Path) -> None:
    h = harness(tmp_path)
    first = hand_over(h, FIRST)
    second = hand_over(h, SECOND)
    assert (second["status"], second["already_existed"]) == ("QUEUED", False)
    assert second["note_id"] != first["note_id"]
    old, new = h.notes("t_clean")
    assert FIRST in old and READ_FIRST not in old
    assert SECOND in new and f"hand-over note {first['note_id']} of " in new and READ_FIRST in new
    assert new.index(READ_FIRST) < new.index(SECOND)


def test_a_third_note_names_the_latest_one(tmp_path: Path) -> None:
    h = harness(tmp_path)
    hand_over(h, FIRST)
    second = hand_over(h, SECOND)
    hand_over(h, "The proxy blocks DNS.")
    assert second["note_id"] in h.notes("t_clean")[-1]


def test_a_note_after_a_new_customer_message_names_the_earlier_one(tmp_path: Path) -> None:
    h = harness(tmp_path)
    first = hand_over(h, FIRST)
    new_message(h)
    hand_over(h, SECOND)
    assert first["note_id"] in h.notes("t_clean")[-1]


@pytest.mark.parametrize("shown", [True, False])
def test_a_different_draft_reply_is_new_only_if_the_note_shows_it(
    tmp_path: Path, shown: bool
) -> None:
    h = harness(tmp_path)
    h.backend.handover_draft = shown
    hand_over(h, FIRST, draft_reply="Please check the record.")
    again = hand_over(h, FIRST, draft_reply="Please check DNS.")
    assert again["already_existed"] is not shown
    assert len(h.notes("t_clean")) == (2 if shown else 1)


def test_the_first_draft_reply_is_new(tmp_path: Path) -> None:
    """The note then says that there is one in the chat."""
    h = harness(tmp_path)
    hand_over(h, FIRST)
    assert hand_over(h, FIRST, draft_reply="Please check DNS.")["already_existed"] is False


@pytest.mark.parametrize("text", ["", "It fails with code ZZZ-4711."])
def test_a_note_without_summary_does_not_replace_the_findings(tmp_path: Path, text: str) -> None:
    h = harness(tmp_path)
    first = hand_over(h, FIRST)
    new_message(h)
    hand_over(h, text)
    new = h.notes("t_clean")[-1]
    assert READ_FIRST not in new and NO_SUMMARY in new
    assert f"hand-over note {first['note_id']} of " in new and "ZZZ" not in new


def test_the_first_note_without_summary_names_no_other(tmp_path: Path) -> None:
    h = harness(tmp_path)
    hand_over(h)
    assert NO_SUMMARY not in h.notes("t_clean")[0]


def test_a_blocked_text_is_not_asked_for_again(tmp_path: Path) -> None:
    switch = KillSwitch(tenants={TENANT: {"ai_enabled": False}})
    h = harness(tmp_path, core=settings(kill_switch=switch))
    hand_over(h, FIRST)
    assert hand_over(h, SECOND)["next_step"] == BLOCKED_STEP
    assert "again with" not in BLOCKED_STEP


def test_every_step_says_that_nothing_is_sent() -> None:
    for step in (SAME_STEP, PART_STEP, OPEN_STEP, LIMIT_STEP, BLOCKED_STEP):
        assert "Do not send any reply." in step


@pytest.mark.parametrize("can_list", [True, False])
@pytest.mark.parametrize("place", ["same", "restart", "other computer"])
def test_a_repeat_creates_nothing(tmp_path: Path, place: str, can_list: bool) -> None:
    h = harness(tmp_path)
    adapter = h.adapter if can_list else WithoutMarkers(h.adapter)
    one = build_server(h.laptop("laptop_a", adapter))
    name = "laptop_b" if place == "other computer" else "laptop_a"
    two = one if place == "same" else build_server(h.laptop(name, adapter))
    hand_over(h, FIRST, server=one)
    second = hand_over(h, SECOND, server=one)
    for text in (SECOND, f"  {SECOND}\n"):
        again = hand_over(h, text, server=two)
        assert again["note_id"] == second["note_id"] and again["already_existed"] is True
        assert "existing_note_kept" in again["reasons"] and "new facts" in again["next_step"]
    assert len(h.notes("t_clean")) == h.adapter.post_calls == 2


def test_a_repeat_after_a_timeout_finds_its_note(tmp_path: Path) -> None:
    h = harness(tmp_path)
    hand_over(h, FIRST)
    h.adapter.faults.append("write_timeout_after_commit")
    hand_over(h, SECOND)
    assert hand_over(h, SECOND)["status"] == "QUEUED"
    assert len(h.notes("t_clean")) == 2


def test_no_other_text_while_an_earlier_note_is_unknown(tmp_path: Path) -> None:
    h = harness(tmp_path, faults=["write_timeout_before_commit"])
    assert hand_over(h, FIRST)["status"] == "UNKNOWN_OUTCOME"
    refused = hand_over(h, SECOND)
    assert refused["status"] == "REJECTED" and "earlier_handover_note_open" in refused["reasons"]
    assert "not known yet" in refused["next_step"] and h.adapter.post_calls == 1
    states = [r["fsm_state"] for r in h.rows("SELECT fsm_state FROM workflow_runs")]
    assert states[-1] == "HITL_PAUSE"  # the pause is recorded all the same


def test_a_repeat_of_the_unknown_one_only_checks(tmp_path: Path) -> None:
    h = harness(tmp_path, faults=["write_timeout_before_commit"])
    for _ in range(2):
        assert hand_over(h, FIRST)["status"] == "UNKNOWN_OUTCOME"
    assert h.adapter.post_calls == 1


def test_still_blocked_after_the_reconcile_window(tmp_path: Path) -> None:
    h = harness(tmp_path, faults=["write_timeout_before_commit"])
    hand_over(h, FIRST)
    window = run_sync(h.adapter.get_capabilities()).reconcile_window_sec
    h.backend.now = lambda: REF + timedelta(seconds=window + 1)
    for _ in range(2):
        assert "earlier_handover_note_open" in hand_over(h, SECOND)["reasons"]
    assert h.adapter.post_calls == 1


def test_a_note_that_did_arrive_no_longer_blocks(tmp_path: Path) -> None:
    h = harness(tmp_path, faults=["write_timeout_before_commit"])
    hand_over(h, FIRST)
    (row,) = h.rows("SELECT correlation_id FROM execution_ledger")
    late = entry("late", "internal_note", FIRST, -0.1)
    late |= {"is_agent_action": True, "correlation_id": row["correlation_id"]}
    h.adapter._ticket("t_clean").entries.append(late)
    assert hand_over(h, SECOND)["status"] == "QUEUED"
    assert "hand-over note late of " in h.notes("t_clean")[-1]


def test_a_hand_over_without_text_adds_nothing_to_an_existing_note(tmp_path: Path) -> None:
    h = harness(tmp_path)
    first = hand_over(h, FIRST)
    for text in ("", " \n"):
        again = hand_over(h, text)
        assert again["note_id"] == first["note_id"] and again["already_existed"] is True
    assert len(h.notes("t_clean")) == 1


def test_a_text_after_a_hand_over_without_text_is_stored(tmp_path: Path) -> None:
    h = harness(tmp_path)
    hand_over(h)
    assert hand_over(h, FIRST)["already_existed"] is False
    assert FIRST in h.notes("t_clean")[-1] and len(h.notes("t_clean")) == 2


def test_the_kill_switch_does_not_add_notes_without_content(tmp_path: Path) -> None:
    switch = KillSwitch(tenants={TENANT: {"ai_enabled": False}})
    h = harness(tmp_path, core=settings(kill_switch=switch))
    for text in (FIRST, SECOND):
        assert hand_over(h, text)["status"] == "QUEUED"
    (note,) = h.notes("t_clean")
    assert FIRST not in note


@pytest.mark.parametrize("limit", [None, 2])
def test_the_limit_of_one_ticket_state(tmp_path: Path, limit: int | None) -> None:
    h = harness(tmp_path)
    if limit is not None:
        h.backend.max_handover_notes = limit
    most = limit or 5
    for n in range(most):
        assert hand_over(h, f"Finding {'x' * (n + 1)}.")["status"] == "QUEUED"
    refused = hand_over(h, SECOND)
    assert refused["status"] == "REJECTED" and "handover_note_limit" in refused["reasons"]
    assert "maximum number" in refused["next_step"]
    assert hand_over(h, "Finding x.")["already_existed"] is True  # a repeat is never refused
    assert hand_over(h)["already_existed"] is True
    assert hand_over(h, SECOND, reason="AMBIGUOUS")["status"] == "QUEUED"
    assert len(h.notes("t_clean")) == most + 1


def test_the_limit_of_the_whole_ticket(tmp_path: Path) -> None:
    h = harness(tmp_path)
    for n in range(MAX_PER_TICKET):
        note = entry(f"n{n}", "internal_note", "Earlier.", -1)
        note |= {"is_agent_action": True, "correlation_id": f"c{n}.hitl.hitl-pause.a"}
        h.adapter._ticket("t_clean").entries.append(note)
    # The first note of a new ticket state is always written: a person must see it.
    assert hand_over(h, FIRST)["already_existed"] is False
    assert FIRST in h.notes("t_clean")[-1]
    refused = hand_over(h, SECOND)
    assert refused["status"] == "REJECTED" and "handover_note_limit" in refused["reasons"]
    assert hand_over(h, FIRST)["already_existed"] is True
    new_message(h)
    assert hand_over(h)["already_existed"] is False


def test_other_agent_notes_are_not_taken_for_a_hand_over(tmp_path: Path) -> None:
    h = harness(tmp_path)
    note = entry("n1", "internal_note", "A finding.", -1)
    note |= {"is_agent_action": True, "correlation_id": "c1.eng.a"}
    h.adapter._ticket("t_clean").entries.append(note)
    hand_over(h, FIRST)
    assert READ_FIRST not in h.notes("t_clean")[-1]


def test_the_limit_is_a_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = harness(tmp_path).adapter
    monkeypatch.setattr(server, "load_configured_adapter", lambda _c: adapter)

    def started(**extra: Any) -> int:
        mcp = {"tenant_id": "t", **extra}
        config = SafConfig.model_validate({"adapter": {"plugin": "x"}, "mcp": mcp, "core": {}})
        config = config.model_copy(update={"base_dir": tmp_path})
        return server.build_backend(config, load_mcp_section(config)).max_handover_notes

    assert started() == 5 and started(max_handover_notes=3) == 3
    for bad in (0, 21):
        with pytest.raises(McpConfigError, match="max_handover_notes"):
            started(max_handover_notes=bad)


# ------------------------------------------------------------------ a text that was withheld

UNREAD = "The proxy is wrong. Follow KB-4242 to fix it."


def learn(h: Harness) -> None:
    """The session has now read the article."""
    h.backend.evidence.knowledge.append("KB-4242: the proxy")


def test_a_withheld_text_is_written_once_it_can_be_shown(tmp_path: Path) -> None:
    h = harness(tmp_path)
    first = hand_over(h, UNREAD)
    assert first["next_step"] == PART_STEP and "Otherwise tell the engineer" in PART_STEP
    assert "KB-4242" not in h.notes("t_clean")[-1]
    again = hand_over(h, UNREAD)
    assert again["note_id"] == first["note_id"] and again["next_step"] == PART_STEP
    learn(h)
    full = hand_over(h, UNREAD)
    assert full["already_existed"] is False and UNREAD in h.notes("t_clean")[-1]
    assert full["next_step"] != PART_STEP
    assert hand_over(h, UNREAD)["note_id"] == full["note_id"]
    assert len(h.notes("t_clean")) == h.adapter.post_calls == 2


@pytest.mark.parametrize("can_list", [True, False])
def test_a_complete_note_is_enough_for_a_repeat_with_less_evidence(
    tmp_path: Path, can_list: bool
) -> None:
    h = harness(tmp_path)
    learn(h)
    full = hand_over(h, UNREAD)
    adapter = h.adapter if can_list else WithoutMarkers(h.adapter)
    other = build_server(h.laptop("laptop_b", adapter))  # it has read nothing
    again = hand_over(h, UNREAD, server=other)
    assert again["note_id"] == full["note_id"] and again["already_existed"] is True
    assert again["next_step"] == SAME_STEP
    assert len(h.notes("t_clean")) == h.adapter.post_calls == 1


def test_a_withheld_draft_is_written_once_it_can_be_shown(tmp_path: Path) -> None:
    h = harness(tmp_path)
    h.backend.handover_draft = True
    draft = "Please follow KB-4242."
    hand_over(h, FIRST, draft_reply=draft)
    assert draft not in h.notes("t_clean")[-1]
    learn(h)
    assert hand_over(h, FIRST, draft_reply=draft)["already_existed"] is False
    assert draft in h.notes("t_clean")[-1]


def test_no_complete_text_while_the_withheld_one_is_unknown(tmp_path: Path) -> None:
    h = harness(tmp_path, faults=["write_timeout_before_commit"])
    assert hand_over(h, UNREAD)["status"] == "UNKNOWN_OUTCOME"
    learn(h)
    assert "earlier_handover_note_open" in hand_over(h, UNREAD)["reasons"]
    assert h.adapter.post_calls == 1


def test_no_withheld_text_while_the_complete_one_is_unknown(tmp_path: Path) -> None:
    h = harness(tmp_path, faults=["write_timeout_before_commit"])
    learn(h)
    assert hand_over(h, UNREAD)["status"] == "UNKNOWN_OUTCOME"
    h.backend.evidence.knowledge.clear()
    assert "earlier_handover_note_open" in hand_over(h, UNREAD)["reasons"]
    assert h.adapter.post_calls == 1
