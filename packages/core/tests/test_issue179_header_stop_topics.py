"""Issue #179: a request in the left-out header of a forwarded mail is a reason for a person."""

from __future__ import annotations

from pathlib import Path

import pytest
from core_testkit import Harness, When, entry, rule_based, ticket
from saf_core.guardrails.quoted import quoted_text

SENDER = "From: Anna <anna@example.test>\nSent: Monday\nTo: desk@example.test"
TEXT = "The export stops at 5 %."


def forwarded(subject: str, text: str = TEXT) -> str:
    return f"Please see below.\n\n{SENDER}\nSubject: {subject}\n\n{text}"


def quoted(tmp_path: Path, body: str) -> str:
    return quoted_text(Harness(tmp_path, [ticket("t1", "Export", body)]).bundle("t1"))


def reasons(tmp_path: Path, body: str) -> list[str]:
    h = Harness(tmp_path, [ticket("t1", "Export", body)], llm=rule_based())
    decision = h.run("t1").decision
    assert decision is not None
    return [reason for reason in decision.reasons if reason.startswith("stop_topic:")]


@pytest.mark.parametrize(
    ("body", "topic"),
    [
        (forwarded("I want a refund"), "billing_refund"),
        (forwarded("Re: Fw: Delete my account"), "gdpr_delete"),
        (forwarded("Please reset my password"), "access_reset"),
        (forwarded("I want a &amp;#114;efund"), "billing_refund"),
        # Only a heading, with and without the marks of a mail program.
        (forwarded("Password reset"), "access_reset"),
        (forwarded("Re: Password reset"), "access_reset"),
        (forwarded("Account reset request"), "access_reset"),
        (forwarded("FW: Re: Licence transfer to Anna"), "licensing_transfer"),
        (f"On Monday Anna wrote: I want a refund\n> hello\n\n{TEXT}", "billing_refund"),
        # Only the subject and the text together say what is wanted.
        (forwarded("My account", "Please delete it."), "gdpr_delete"),
    ],
)
def test_a_request_in_the_header_needs_a_person(tmp_path: Path, body: str, topic: str) -> None:
    assert reasons(tmp_path, body) == [f"stop_topic:{topic}"]


@pytest.mark.parametrize(
    "body",
    [
        forwarded("Export"),
        forwarded("Your terms of payment"),
        forwarded("Invoice 2026-1"),
        forwarded("Export").replace("desk@", "refund@"),
        f"On Monday Anna wrote:\n> I want a refund\n\n{TEXT}",
        TEXT,
    ],
)
def test_an_ordinary_forwarded_mail_adds_no_stop(tmp_path: Path, body: str) -> None:
    assert reasons(tmp_path, body) == []


def test_the_header_takes_no_stop_away(tmp_path: Path) -> None:
    body = forwarded("Export", "I want a refund.")
    assert reasons(tmp_path, body) == ["stop_topic:billing_refund"]


def test_a_header_in_our_own_answer_adds_no_stop(tmp_path: Path) -> None:
    answer = entry("t1_e1", "staff", forwarded("I want a refund"), When(-1, "staff_a"))
    h = Harness(tmp_path, [ticket("t1", "Export", TEXT, entries=[answer])], llm=rule_based())
    decision = h.run("t1").decision
    assert decision is not None and "stop_topic:billing_refund" not in decision.reasons


def test_without_a_header_there_is_nothing_more_to_read(tmp_path: Path) -> None:
    assert quoted(tmp_path, TEXT) == ""


def test_an_address_and_a_secret_are_masked(tmp_path: Path) -> None:
    text = quoted(tmp_path, forwarded("Pass" + "word: FAKE_Pass987!"))
    assert "[REDACTED" in text and "anna@" not in text and "FAKE_Pass987" not in text
