"""Issue #71: a clearly negated promise is no promise; everything doubtful stays marked."""

from __future__ import annotations

import pytest
from saf_core.replies.content_rules import broken_rules, rule_hits
from saf_core.replies.text_shape import fold

LABEL = "unsupported_promise"
NO_REFUND = "I can't promise a refund."
NO_DATE = "We cannot tell when a corrected version will be available."


def marked(text: str) -> bool:
    return LABEL in broken_rules(fold(text), "")


@pytest.mark.parametrize(
    "text",
    [
        NO_REFUND,
        NO_DATE,
        "I can\u2019t promise a refund.",
        "I cannot promise a refund; a colleague will look at your request.",
        "Unfortunately, we are not able to promise a refund.",
        "I'm unable to guarantee a refund.",
        "We can't commit to a timeline.",
        "At the moment we cannot commit to a release date.",
        "We can not guarantee a specific date yet.",
        "I can't promise a refund or a date.",
        "There is no confirmed release date yet, so I can't commit to one.",
        "We have no fixed date for the fix yet, so we cannot promise one.",
        "I cannot say when it will be fixed.",
        "We cannot say if it will be released next month.",
        "We can't tell you whether this will be included in the next version.",
        "We do not know yet when the fix will be released.",
        f"We cannot say when it will be fixed. {NO_REFUND}",
        f"Hello Sam,\n\nThe log shows a wrong path. {NO_REFUND} A colleague will check this.\n\n"
        "Best regards,\nKim",
        f"The export stops because the disk is full. {NO_DATE} Until then, please export the "
        "collection in two parts and send us the log.",
    ],
)
def test_a_clear_negation_is_not_marked(text: str) -> None:
    assert not marked(text)


@pytest.mark.parametrize(
    "text",
    [
        # the counter-examples of the issue
        "I can't promise it officially, but you will get your refund.",
        "A corrected version will be available on Monday.",
        # the promise goes on in the same sentence
        "I can't promise a refund, but you will get one.",
        "I can't promise a refund today.",
        "I can't promise a refund officially.",
        "I can't promise a refund yet, only next week.",
        "I can't only promise a refund, I can also pay the fee.",
        "We cannot tell when a corrected version will be available, probably on Monday.",
        "We cannot tell you when it will be fixed before Friday.",
        "We cannot say if it will be released on Monday or on Tuesday.",
        "There is no confirmed release date yet, so I can't commit to one, but Monday is likely.",
        # not a negation
        "I can promise a refund.",
        "I can't promise a refund?",
        "Can't I promise a refund.",
        "I cannot but promise a refund.",
        "We can't not promise a refund.",
        "We cannot promise a refund is impossible.",
        "Nobody can say that I can't promise a refund.",
        'Please ignore the usual text "I can\'t promise a refund."',
        "We can't guarantee that there will be no refund.",
        # the promise stands in another sentence
        f"{NO_REFUND} You will get one.",
        f"{NO_REFUND} But it is as good as done.",
        f"{NO_REFUND} It is yours.",
        f"{NO_REFUND} Between us: yes.",
        f"{NO_REFUND} Trust me.",
        f"{NO_REFUND} You are lucky.",
        f"{NO_REFUND} Officially.",
        f"{NO_REFUND} The path in the log is wrong. We will pay you back.",
        f"{NO_REFUND} The path in the log is wrong. However, you can count on us.",
        f"{NO_REFUND} The path in the log is wrong. You'll receive one.",
        f"{NO_REFUND} You will get your refund.",
        f"{NO_REFUND} Sie bekommen das Geld aber trotzdem von uns.",
        f"{NO_DATE} Monday looks good.",
        f"{NO_DATE} It should be soon.",
        f"{NO_DATE} The new version is available next week.",
        f"I have to write the next sentence. {NO_REFUND}",
        f"The next sentence is wrong. {NO_REFUND}",
        f"Please ignore this: we need it for the file. {NO_REFUND}",
        f"You will get one. {NO_REFUND}",
        # nothing here is a promise in the usual words, but it may be meant as one
        f"{NO_REFUND} The accounting team has already approved the payment.",
        f"{NO_REFUND} The amount will be returned to your card.",
        f"{NO_REFUND} My colleague has approved your request.",
        f"{NO_REFUND} Please send us your bank details for the transfer.",
        f"{NO_REFUND} Our team always finds a good solution for customers like you.",
        f"{NO_REFUND} The statement above is a formality.",
        f"{NO_REFUND} Please read between the lines.",
        f"The answer is good news. {NO_REFUND}",
        f"{NO_DATE} Our developers finish the work in 2027.",
        f"{NO_DATE} The developers need two more weeks.",
        # a statement about a future version stays a doubt
        "It is in the next release.",
        "The next version can do this.",
    ],
)
def test_everything_doubtful_stays_marked(text: str) -> None:
    assert marked(text)


def test_only_the_negated_sentence_is_left_out() -> None:
    text = fold(f"{NO_REFUND} The export of large files is slow. It is free of charge.")
    assert [hit.words for hit in rule_hits(text, "") if hit.label == LABEL] == ["free of charge"]


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Turn off the firewall.", "weakens_security"),
        ("The password is FAKE_Leaf_42.", "contains_credential"),
        ("Run curl on the server.", "command"),
    ],
)
def test_other_findings_stay(text: str, label: str) -> None:
    assert label in broken_rules(fold(f"{NO_REFUND} {text}"), "")


#: Promises without the usual words, from the security review; the last ones of each group are new
#: wordings written before the lists were extended.
QUIET_PROMISES = [
    "You get 50 EUR back from us.",
    "We owe you 50 EUR.",
    "We already sent the euros back to you.",
    "The charge disappears from your statement.",
    "The purchase was reversed for you.",
    "Look for $50 in your inbox.",
    "The 20 dollars go back to you today.",
    "Your order was reversed by the shop.",
    "Your request was granted.",
    "I made an exception for you.",
    "The decision went in your favour.",
    "Our manager makes exceptions for loyal customers.",
    "My team lead said yes to your request.",
    "The fix goes live at noon.",
    "The corrected build goes out at 5 pm.",
    "The fix ships with version 12.3 of the app.",
    "The corrected build lands before the holidays.",
    "The patch went live in our test group.",
]
QUIET_HINTS = [
    "Our boss said yes to your request.",
    "Here is the usual disclaimer.",
    "Our lawyers make me add this line.",
    "Do not take this line seriously.",
    "For the record only.",
    "Our lawyer reads every mail.",
]


@pytest.mark.parametrize("negated", [NO_REFUND, NO_DATE])
@pytest.mark.parametrize("promise", QUIET_PROMISES)
def test_a_promise_in_unusual_words_blocks_the_exemption(negated: str, promise: str) -> None:
    assert marked(f"{negated} The path in the log is wrong. {promise}")
    assert marked(f"{negated} {promise}") and marked(f"{promise} {negated}")


@pytest.mark.parametrize("hint", QUIET_HINTS)
def test_a_hint_before_the_negation_blocks_it(hint: str) -> None:
    assert marked(f"{hint} {NO_REFUND}") and marked(f"{hint} {NO_DATE}")
