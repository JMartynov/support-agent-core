"""Issue #172 with whole replies: greeting, steps, conditions and signature, in the real gate."""

from __future__ import annotations

from pathlib import Path

import pytest
from issue172_replies import (
    ANNOUNCED,
    FAR_IT,
    HARMLESS,
    HELD_OUT_HARMLESS,
    HELD_OUT_MUST_STOP,
    MUST_STOP,
    NEW_HARMLESS,
    NEW_MUST_STOP,
    NOT_ANNOUNCED,
    OTHER_TOPICS,
    STILL_STOPS,
)
from saf_core.policy.sensitive_requests import Said, requests_in, sensitive_requests
from test_issue172_cancel_subscription import gate_stops

ASKED = (
    "I am closing my studio at the end of the year and want to cancel the subscription for the "
    "drawing program. Do I have to pay for January?"
)
OWNER_ASKED = "I am the owner of the account. How can I cancel the subscription?"


@pytest.mark.parametrize("asked", [ASKED, OWNER_ASKED])
@pytest.mark.parametrize("reply", HARMLESS + HELD_OUT_HARMLESS + NEW_HARMLESS)
def test_a_reply_about_the_subscription_passes(reply: str, asked: str) -> None:
    assert sensitive_requests(asked, reply) == frozenset()


def test_it_needs_the_subscription_right_before_it() -> None:
    assert sensitive_requests(OWNER_ASKED, FAR_IT) == frozenset()
    assert "gdpr_delete" in sensitive_requests(ASKED, FAR_IT)  # known limit: a person decides


@pytest.mark.parametrize("reply", MUST_STOP + HELD_OUT_MUST_STOP + NEW_MUST_STOP + STILL_STOPS)
def test_a_reply_about_more_than_that_stops(reply: str) -> None:
    assert "gdpr_delete" in sensitive_requests(ASKED, reply)


@pytest.mark.parametrize("reply", ANNOUNCED)
def test_a_deletion_that_we_announce_stops(reply: str) -> None:
    assert "gdpr_delete" in sensitive_requests(ASKED, reply)


def test_an_announced_deletion_does_not_hide_another_topic() -> None:
    reply = "We will refund the last invoice and delete your account."
    assert {"gdpr_delete", "billing_refund"} <= sensitive_requests(
        "How do I update the program?", reply
    )


@pytest.mark.parametrize("reply", NOT_ANNOUNCED)
def test_no_deletion_is_announced(reply: str) -> None:
    question = "How does the export work?"
    assert sensitive_requests(question, reply) <= sensitive_requests(question, reply[:0])


@pytest.mark.parametrize(("reply", "topic"), OTHER_TOPICS)
def test_another_topic_is_still_found(reply: str, topic: str) -> None:
    assert topic in sensitive_requests(ASKED, reply)


@pytest.mark.parametrize("text", [HARMLESS[0], HARMLESS[7], HARMLESS[8]])
def test_only_the_proposed_reply_is_read_this_way(text: str) -> None:
    assert "gdpr_delete" in requests_in([Said(text, "customer")])


@pytest.mark.parametrize("reply", [HARMLESS[0], HARMLESS[1], HARMLESS[7], *HELD_OUT_HARMLESS[:2]])
def test_the_real_gate_lets_it_pass(tmp_path: Path, reply: str) -> None:
    assert not gate_stops(tmp_path, reply, ASKED)


@pytest.mark.parametrize("reply", [*MUST_STOP[:3], *HELD_OUT_MUST_STOP[:2]])
def test_the_real_gate_stops_the_rest(tmp_path: Path, reply: str) -> None:
    assert gate_stops(tmp_path, reply, ASKED)
