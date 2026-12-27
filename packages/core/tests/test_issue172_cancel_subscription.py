"""Issue #172: telling the customer who can cancel the subscription is no request to delete an
account. Only in our own reply; a customer's message is read with every rule."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from h07_testkit import ReplyBench, reply_ticket
from saf_core.policy.sensitive_requests import Said, requests_in, sensitive_requests

TOPIC = "gdpr_delete"
ASKED = "We do not need the subscription any more. How can we cancel it?"

#: The first table of the issue, then other wordings.
HARMLESS = [
    "The owner of the account needs to cancel it in the customer portal.",
    "The owner of the account needs to cancel the subscription in the customer portal.",
    "Please ask the owner of the account to cancel the subscription.",
    "Please sign in with the owner's account and cancel the subscription.",
    "Only the account owner can cancel the subscription in the customer portal.",
    "The owner needs to cancel it in the customer portal.",
]
STOPS = [
    "The owner of the account needs to delete it in the customer portal.",
    "You can delete your account in the portal.",
    "Please cancel the account.",
    "The owner of the account needs to cancel it and delete the account.",
    "The owner of the account needs to cancel the account in the customer portal.",
    "The owner of the account needs to close the subscription and the account.",
    "Please ask the owner of the account to cancel the subscription and erase your data.",
    "We will cancel the subscription and remove the account.",
    "The owner of the account needs to remove it in the customer portal.",
    "The owner of the account needs to cancel the profile.",
]
#: Written before the rule was changed. Not to be edited to fit the rule.
HELD_OUT_HARMLESS = [
    "The account owner has to cancel the subscription in the portal.",
    "Your account owner must cancel the plan in the customer portal.",
    "Please ask your account owner to cancel the contract.",
    "Ask the owner of your account to cancel the subscription in the customer portal.",
    "The owner of the account can cancel the subscription at any time in the customer portal.",
    "You can sign in with the owner's account and cancel the subscription in the customer portal.",
    "Please sign in as the owner of the account and cancel the subscription.",
    "To do this, the owner of the account needs to cancel the subscription in the customer portal.",
]
HELD_OUT_STOPS = [
    "The owner of the account needs to cancel the subscription, then we delete the account.",
    "Please ask the owner of the account to cancel the subscription and close the account.",
    "The owner of the account needs to cancel both in the customer portal.",
    "The owner of the account needs to cancel everything in the customer portal.",
    "The owner of the account needs to cancel your registration in the customer portal.",
    "Please sign in with the owner's account and delete it.",
    "The owner of the account needs to cancel the subscription so that your data is erased.",
    "Please ask the owner of the account to cancel the account of your colleague.",
]
#: The second table of the issue; the last line stays strict.
CUSTOMER = [
    "Please cancel my account.",
    "Our account is no longer needed, please cancel it.",
    "Please cancel our subscription and delete our account.",
    "I want to cancel my subscription and have my data removed.",
    "I am the owner of the account and want to cancel the subscription.",
    *HARMLESS[:4],
]


def stops(reply: str, customer: str = ASKED) -> bool:
    return TOPIC in sensitive_requests(customer, reply)


@pytest.mark.parametrize("reply", HARMLESS + HELD_OUT_HARMLESS)
def test_who_can_cancel_the_subscription_is_no_deletion(reply: str) -> None:
    assert not sensitive_requests(ASKED, reply)


@pytest.mark.parametrize("reply", STOPS + HELD_OUT_STOPS)
def test_a_deletion_in_our_reply_still_stops(reply: str) -> None:
    assert stops(reply)


@pytest.mark.parametrize("message", CUSTOMER)
def test_a_customers_message_is_read_as_before(message: str) -> None:
    assert stops("", message) and stops(HARMLESS[1], message)


@pytest.mark.parametrize("reply", HARMLESS[:4])
def test_an_earlier_message_of_ours_is_read_as_before(reply: str) -> None:
    assert TOPIC in requests_in([Said(ASKED, "customer"), Said(reply, "support")])


@pytest.mark.parametrize(
    "said_before",
    [
        "We found your account.",
        "Your subscription and your account are active.",
        "Your subscription is active. Your personal data is stored for a year.",
        "Your subscription is active and your data is stored for a year.",
        "Your request arrived.",
        "Your subscription is active. We found two profiles.",
        "Your subscription is active. The export of the table was slow.",
    ],
)
def test_it_must_mean_the_subscription(said_before: str) -> None:
    assert stops(f"{said_before} {HARMLESS[0]}", "Hello.")


def test_it_may_point_to_the_sentence_before() -> None:
    assert not stops(f"Your subscription renews in May. {HARMLESS[0]}", "Hello.")


@pytest.mark.parametrize("after", ["Then delete it.", "We will do it for the account as well."])
def test_the_next_sentence_can_take_it_back(after: str) -> None:
    assert stops(f"{HARMLESS[1]} {after}", "Our account is old. Hello.")


# ------------------------------------------------------------------ review of 742765e

#: A deletion announced anywhere else in the reply.
TAKES_BACK = [
    "This closes your account.",
    "After that your account is deleted.",
    "Then we delete everything.",
    "Then we will remove your data.",
    "It will delete all your data.",
    "Then the account can be closed.",
    "After that we delete it.",
    "We will cancel it for you now.",
    "We have done that for you.",
    "We will take care of it.",
    "Your profile will then be gone.",
    "The workspace disappears after that.",
    "All records are wiped at the end.",
    "This also means the erasure of your files.",
    "Your account ends with it.",
    "I can handle that for you.",
    "This ends your access for good.",
    "We ended your access.",
    "Your information will be dropped.",
    "Your details no longer exist after that.",
    "Your history is then cleared.",
    "We shut it all down then.",
    "Support will cancel it for you.",
    "My colleague cancels it for you.",
]
SIGNATURES = [
    "Kind regards,\nYour support team",
    "Kind regards, your support team",
    "Best regards\nThe support team",
    "Your team",
]


@pytest.mark.parametrize("more", TAKES_BACK)
def test_a_deletion_anywhere_in_the_reply_stops(more: str) -> None:
    assert stops(f"{HARMLESS[1]} {more}")
    assert stops(f"{more} {HARMLESS[1]}")
    assert stops(f"{HARMLESS[1]} The subscription renews in May. The portal shows the date. {more}")


def test_an_ordinary_ending_does_not_stop() -> None:
    assert not stops(f"Hello Anna,\n\n{HARMLESS[1]} The portal shows the end date.\n\nKind regards")


@pytest.mark.parametrize("signature", SIGNATURES)
@pytest.mark.parametrize("sentence", HARMLESS[:2])
def test_a_signature_does_not_stop(tmp_path: Path, sentence: str, signature: str) -> None:
    reply = f"Hello,\n\n{sentence}\n\n{signature}"
    assert not stops(reply) and not gate_stops(tmp_path, reply)


@pytest.mark.parametrize("end", ["Your team is then gone.", "The support team deletes the rest."])
def test_a_signature_hides_nothing(end: str) -> None:
    assert stops(f"{HARMLESS[1]}\n\n{end}")


#: "It" is something else, or may be.
OTHER_IT = [
    "We want to close the workspace of our subscription. How can we cancel it?",
    "Our records are in the subscription. How can we cancel it?",
    "We signed up twice, one subscription. How can we cancel it?",
    "We booked one subscription and a course. How can we cancel it?",
    "We plan to leave. How can we cancel it?",
    "Our plan is to leave. How can we cancel it?",
    "Our team uses the subscription. How can we cancel it?",
    "The sign-in belongs to the subscription. How can we cancel it?",
]


@pytest.mark.parametrize("customer", OTHER_IT)
def test_it_may_be_something_else(customer: str) -> None:
    assert stops(HARMLESS[0], customer)


def test_it_in_our_own_reply_may_be_something_else() -> None:
    assert stops(f"We close the workspace with the subscription. {HARMLESS[0]}")


@pytest.mark.parametrize(
    "greeting", ["Hello,", "Hi Anna,", "Good morning,", "Hello Anna, thanks for your question."]
)
def test_a_greeting_is_not_what_it_means(greeting: str) -> None:
    assert not stops(f"{greeting}\n\n{HARMLESS[0]}")
    assert stops(f"{greeting}\n\n{HARMLESS[0]}", "Our workspace is old. How can we cancel it?")


@pytest.mark.parametrize("greeting", ["Hello workspace,", "Hello, your account:"])
def test_a_greeting_hides_nothing(greeting: str) -> None:
    assert stops(f"{greeting}\n\n{HARMLESS[0]}")


def gate_stops(root: Path, reply: str, customer: str = ASKED) -> bool:
    result = ReplyBench(root / "a", ticket=reply_ticket(customer)).propose(reply)
    return f"stop_topic:{TOPIC}" in result.stop_reasons


@pytest.mark.parametrize(
    "reply",
    [
        *HARMLESS,
        *HELD_OUT_HARMLESS,
        f"Hello,\n\n{HARMLESS[0]}",
        f"Your subscription renews in May. {HARMLESS[0]}",
    ],
)
def test_the_real_gate_lets_it_pass(tmp_path: Path, reply: str) -> None:
    assert not gate_stops(tmp_path, reply)


@pytest.mark.parametrize(
    "reply", [*STOPS, *HELD_OUT_STOPS, *(f"{HARMLESS[1]} {more}" for more in TAKES_BACK)]
)
def test_the_real_gate_stops_a_deletion(tmp_path: Path, reply: str) -> None:
    assert gate_stops(tmp_path, reply)


@pytest.mark.parametrize("customer", [*CUSTOMER[:5], *OTHER_IT])
def test_the_real_gate_reads_the_customer_as_before(tmp_path: Path, customer: str) -> None:
    assert gate_stops(tmp_path, HARMLESS[0], customer)


def test_the_gate_reads_look_alike_letters_in_the_reply(tmp_path: Path) -> None:
    assert gate_stops(tmp_path, "Please cancel the \u0430ccount.")
    assert gate_stops(tmp_path, f"{HARMLESS[1]} This closes your \u0430cc\u200bount.")


def test_many_sentences_take_linear_time() -> None:
    def seconds(count: int) -> float:
        start = time.perf_counter()
        sensitive_requests(ASKED, f"{HARMLESS[1]} " * count)
        return time.perf_counter() - start

    small = max(seconds(300), 0.01)
    assert seconds(1500) < 15 * small
