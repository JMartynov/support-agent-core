"""Amounts of money are compared by currency and value, in every common way to write them."""

from __future__ import annotations

import time

import pytest
from saf_core.guardrails.grounding import extract_entities, ungrounded


def refused(evidence: str, reply: str) -> list[str]:
    return ungrounded(extract_entities(f"It costs {reply} once."), f"You wrote {evidence}, right?")


@pytest.mark.parametrize(
    ("evidence", "reply"),
    [
        ("2.500,00 €", "1.500,00 €"),
        ("EUR 1.500,00", "EUR 1.500,99"),
        ("2 500 €", "9 500 €"),
        ("2\u202f500 €", "9\u202f500 €"),
        ("2'500.00 CHF", "9'500.00 CHF"),
        ("10 EUR", "1.000 EUR"),
        ("10 EUR", "10.000 EUR"),
        ("EUR 1.500", "EUR 1.500,00"),  # 1.500 can mean two things: nobody guesses
        ("1.500 EUR", "1500 EUR"),
        ("10 EUR", "10 USD"),
        ("$100", "100 USD"),  # the sign may stand for another dollar
        ("1.500.000 €", "1.500.001 €"),
        ("x1.200 €", "x1.500 €"),
        ("100 €", "100 000 €"),
        ("5,- €", "6,- €"),
        ("50 €", "0,50 €"),
        ("100$", "900$"),
        ("order 1500", "1500 €"),
        ("00 €", "1.500,00 €"),
    ],
)
def test_another_amount_is_refused(evidence: str, reply: str) -> None:
    assert refused(evidence, reply)
    assert not refused(reply, reply)


@pytest.mark.parametrize(
    ("evidence", "reply"),
    [
        ("EUR 1.500,00", "1.500,00 EUR"),
        ("2500.00 EUR", "2,500.00 EUR"),
        ("2.500,00 €", "2500 euros"),
        ("2 500 €", "EUR 2,500.00"),
        ("2\u00a0500,50 €", "€2500.5"),
        ("2'500.00 CHF", "CHF 2500"),
        ("1.500.000 €", "1,500,000 EUR"),
        ("100 USD", "$100"),
        ("100 CAD", "$100"),
        ("5,- €", "5 €"),
        ("£5", "5 pounds"),
        ("0,50 €", "€0.5"),
        ("in 2024 500 €", "500 €"),
        ("$1", "$1.00"),
    ],
)
def test_the_same_amount_in_another_form_passes(evidence: str, reply: str) -> None:
    assert refused(evidence, reply) == []


@pytest.mark.parametrize("text", ["echo 5 $HOME", "[0-9]{3}$", "30 %", "20 minutes", "1.500"])
def test_what_is_not_an_amount(text: str) -> None:
    assert extract_entities(text) == []


@pytest.mark.parametrize(
    "part", ["1", "1.", "1 ", "100 ", "1,000.", "€", "$1", "€ 1 ", "1€", "1-", "EUR", "1'"]
)
def test_hostile_text_takes_linear_time(part: str) -> None:
    started = time.perf_counter()
    text = part * (100_000 // len(part))
    ungrounded(extract_entities(text), text)
    assert time.perf_counter() - started < 5
