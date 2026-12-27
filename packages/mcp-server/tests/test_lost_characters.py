"""Characters that a helpdesk cannot keep, for example the French quotation mark.

The model hears of them before it writes, and a draft with them is refused at once, not first
when it is sent."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp_testkit import CLEAN, KNOWLEDGE, Harness
from saf_adapter_sdk.fake_extras import FakeFullAdapter
from saf_core.replies.characters import named
from saf_core.replies.desk import NOT_KEPT
from test_h07_reply_tools import TEXT, ReplyHarness


class LosesCharacters(FakeFullAdapter):
    unstorable = ((0xA9, 0xAE), (0xB0, 0xB0), (0x10000, 0x10FFFF))


@pytest.mark.parametrize(
    ("sign", "name"),
    [("\u00ad", "U+00AD (SOFT HYPHEN)"), ("\U000e0041", "U+E0041 (TAG LATIN CAPITAL LETTER A)")],
)
def test_an_invisible_sign_is_named_by_its_code(h: ReplyHarness, sign: str, name: str) -> None:
    refused = h.prepare(CLEAN["ticket_id"], f"{TEXT} Open the net{sign}work page.")
    assert refused["status"] == "REJECTED" and NOT_KEPT in refused["reasons"]
    assert f"cannot keep {name}:" in refused["next_step"] and sign not in refused["next_step"]


def test_at_most_ten_signs_are_named() -> None:
    assert named([chr(0x1F600 + i) for i in range(12)]).endswith("\U0001f609 and 2 more")


@pytest.fixture
def h(tmp_path: Path) -> ReplyHarness:
    adapter = LosesCharacters(tickets=[CLEAN], knowledge=KNOWLEDGE)
    return ReplyHarness(tmp_path, [CLEAN], adapter)


def test_the_bundle_names_the_signs_before_a_reply_is_written(h: ReplyHarness) -> None:
    bundle = h.ok("read_ticket:messages", {"ticket_id": CLEAN["ticket_id"]})
    assert bundle["reply_characters_to_avoid"] == ["«", "°", "©", "®", "emoji"]


def test_nothing_is_named_without_replies_or_without_losses(tmp_path: Path) -> None:
    arguments = {"ticket_id": CLEAN["ticket_id"]}
    for harness in (Harness(tmp_path, [CLEAN]), ReplyHarness(tmp_path, [CLEAN])):
        bundle = harness.ok("read_ticket:messages", arguments)
        assert bundle["reply_characters_to_avoid"] == []


def test_a_draft_with_such_a_sign_is_refused_and_the_sign_is_named(h: ReplyHarness) -> None:
    refused = h.prepare(CLEAN["ticket_id"], f"{TEXT} Open «Network».")
    assert refused["status"] == "REJECTED"
    assert refused["reasons"] == [NOT_KEPT]
    assert "cannot keep «:" in refused["next_step"] and "Correct the text" in refused["next_step"]
    status = h.ok("read_ticket:replies", {"ticket_id": CLEAN["ticket_id"]})
    assert status["replies"] == []
    kept = h.prepare(CLEAN["ticket_id"], f"{TEXT} Open “Network”.")
    assert kept["status"] == "PREPARED"


def test_all_reasons_come_at_once(h: ReplyHarness) -> None:
    refused = h.prepare(CLEAN["ticket_id"], f"{TEXT} It is 20 °C.\n\n\nBye «you»")
    assert {NOT_KEPT, "blank_lines"} <= set(refused["reasons"])
    assert "cannot keep °, «:" in refused["next_step"]
