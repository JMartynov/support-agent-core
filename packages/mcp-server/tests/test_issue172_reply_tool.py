"""Issue #172 through the tool itself: who can cancel the subscription is no stop topic."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp_testkit import ticket
from test_h07_reply_tools import ReplyHarness

ASKED = "We do not need the subscription any more. How can we cancel it?"
SENTENCE = "The owner of the account needs to cancel it in the customer portal."
STOP = "stop_topic:gdpr_delete"


def reasons(tmp_path: Path, reply: str, customer: str = ASKED) -> list[str]:
    h = ReplyHarness(tmp_path, [ticket("t_cancel", "Subscription", customer)])
    return [str(reason) for reason in h.prepare("t_cancel", reply).get("reasons", [])]


@pytest.mark.parametrize("before", ["", "Hello,\n\n"])
def test_the_sentence_is_no_stop_topic(tmp_path: Path, before: str) -> None:
    assert STOP not in reasons(tmp_path, before + SENTENCE)


@pytest.mark.parametrize("after", ["This closes your account.", "Then we delete everything."])
def test_a_deletion_after_it_goes_to_a_person(tmp_path: Path, after: str) -> None:
    assert STOP in reasons(tmp_path, f"{SENTENCE} {after}")


def test_a_customer_who_wants_a_deletion_gets_a_person(tmp_path: Path) -> None:
    assert STOP in reasons(tmp_path, SENTENCE, "Please cancel our account.")
