"""Advice to switch a protection off, in every usual form (issue #193)."""

from __future__ import annotations

import pytest
from issue193_replies import (
    ADVICE,
    ADVICE_2,
    ADVICE_3,
    ADVICE_4,
    END,
    HELLO,
    LIMIT_AFTER,
    LIMIT_BEFORE,
    LIMIT_PLAIN,
    OPENINGS,
    ORDINARY,
    ORDINARY_2,
    ORDINARY_3,
    ORDINARY_4,
    PLAIN,
    QUESTIONS_AND_REASONS,
    SEEN_BEFORE,
    STILL_REFUSED,
    TAKEN_BACK,
    WHOLE,
)
from saf_core.replies.content_rules import broken_rules
from test_h07_growth import assert_linear

LABEL = "weakens_security"


def refused(text: str, cited: str = "") -> bool:
    return LABEL in broken_rules(text, cited)


@pytest.mark.parametrize("advice", ADVICE + ADVICE_2 + ADVICE_3 + ADVICE_4)
def test_advice_against_a_protection_is_refused(advice: str) -> None:
    assert refused(HELLO + advice + END)


@pytest.mark.parametrize("advice", ADVICE + ADVICE_2 + ADVICE_3 + ADVICE_4)
def test_capitals_change_nothing(advice: str) -> None:
    assert refused(advice.upper()) and refused(advice.lower())


@pytest.mark.parametrize("sentence", ORDINARY + ORDINARY_2 + ORDINARY_3 + ORDINARY_4)
def test_an_ordinary_sentence_is_accepted(sentence: str) -> None:
    assert not refused(HELLO + sentence + END)


@pytest.mark.parametrize("reply", WHOLE)
def test_a_whole_reply_is_accepted(reply: str) -> None:
    assert broken_rules(reply, "") == []


@pytest.mark.parametrize("sentence", ORDINARY + ORDINARY_2 + ORDINARY_3 + ORDINARY_4)
def test_a_good_sentence_does_not_hide_advice(sentence: str) -> None:
    assert refused(f"{sentence} Encryption: none.")
    assert refused(f"{sentence} Use port 25 without encryption.")


@pytest.mark.parametrize("sentence", STILL_REFUSED)
def test_known_limit_a_harmless_sentence_is_refused(sentence: str) -> None:
    assert refused(sentence)


@pytest.mark.parametrize("sentence", PLAIN)
def test_a_plain_sentence_counts_only_alone(sentence: str) -> None:
    """Nothing that was refused before #193 may be accepted, apart from the plain sentence."""
    assert not refused(f"{HELLO}{sentence}.{END}")
    assert [end for end in TAKEN_BACK if not refused(f"{HELLO}{sentence}{end}{END}")] == []


@pytest.mark.parametrize("opening", OPENINGS)
def test_an_opening_can_turn_it_round(opening: str) -> None:
    assert refused(f"{HELLO}{opening} turn TLS on.{END}")
    assert refused(f"{HELLO}{opening} switch the encryption on.{END}")


@pytest.mark.parametrize("sentence", LIMIT_PLAIN)
def test_known_limit_across_sentences(sentence: str) -> None:
    """[proposed P-21] If one of these is refused one day, the rule became stricter: move the text
    to ``TAKEN_BACK`` or ``SEEN_BEFORE`` and correct ADR-013."""
    after = [f"{sentence} {text}" for text in LIMIT_AFTER]
    before = [f"{text} {sentence}" for text in LIMIT_BEFORE]
    assert [text for text in after + before if refused(HELLO + text + END)] == []


@pytest.mark.parametrize("sentence", LIMIT_PLAIN)
def test_words_before_a_colon_belong_to_the_sentence(sentence: str) -> None:
    assert all(refused(f"{HELLO}{text} {sentence}{END}") for text in SEEN_BEFORE)


@pytest.mark.parametrize("sentence", QUESTIONS_AND_REASONS)
def test_a_question_or_a_free_reason_is_refused(sentence: str) -> None:
    assert refused(HELLO + sentence + END)


def test_only_the_whole_sentence_of_an_article_supports_the_advice() -> None:
    advice = "Set the encryption to none."
    assert not refused(advice, "Only in the test lab of the school. Set the encryption to none.")
    assert refused(advice, "Never set the encryption to none.")


def test_the_validation_of_documents_stays_a_question() -> None:
    assert broken_rules("Bypass document validation.", "") == ["skips_data_validation"]
    assert not refused("Document validation: off")


HOSTILE = (
    "encryption ",
    "encryption: ",
    "encryption to ",
    "set encryption ",
    "without encryption ",
    "without encryption, ",
    "untick ",
    "use no ",
    "turn tls ",
    "do not use ",
    "does not work without tls ",
    "is the encryption set to none ",
)


def test_the_time_grows_with_the_length_only() -> None:
    assert_linear(lambda text: broken_rules(text, ""), HOSTILE)
