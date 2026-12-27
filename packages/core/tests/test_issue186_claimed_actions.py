"""Claims about our own actions are questions for the engineer (issue #186)."""

from __future__ import annotations

import pytest
from issue186_replies import CLAIMS, END, HELLO, ORDINARY, WHOLE
from saf_core.replies.claimed_actions import LABEL
from saf_core.replies.doubts import DOUBTFUL, MAX_DOUBTS, located, questions, too_many


def labels(text: str) -> list[str]:
    return [places[0].label for places in questions(text, located(text, ""))]


@pytest.mark.parametrize("claim", CLAIMS)
def test_a_claim_is_a_question(claim: str) -> None:
    assert LABEL in labels(HELLO + claim + END)


@pytest.mark.parametrize("claim", CLAIMS)
def test_capitals_and_line_breaks_change_nothing(claim: str) -> None:
    assert LABEL in labels(claim.upper()) and LABEL in labels(claim.replace(" ", "\n"))


@pytest.mark.parametrize("sentence", ORDINARY)
def test_an_ordinary_sentence_is_no_claim(sentence: str) -> None:
    assert LABEL not in labels(HELLO + sentence + END)


@pytest.mark.parametrize(("reply", "marks"), WHOLE)
def test_an_ordinary_reply_stays_below_the_limit(reply: str, marks: int) -> None:
    assert len(labels(reply)) == marks <= MAX_DOUBTS
    assert not too_many(reply, located(reply, ""))


def test_the_mark_covers_the_words_of_the_claim() -> None:
    text = "Hello,\n\nyour ticket has been\nassigned to a colleague."
    (mark,) = located(text, "")
    assert text[mark.start : mark.end] == "your ticket has been\nassigned"


def test_an_article_does_not_make_a_claim_true() -> None:
    text = "Your ticket has been assigned to a colleague."
    assert [mark.label for mark in located(text, text.lower())] == [LABEL]


def test_a_condition_counts_only_right_before_the_claim() -> None:
    assert labels("Once it has been assigned, wait.") == []
    assert labels("Once again: it has been assigned.") == [LABEL]


def test_the_person_is_told_what_to_confirm() -> None:
    assert "only if you know that it is true" in DOUBTFUL[LABEL]
