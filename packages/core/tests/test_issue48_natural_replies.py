"""Everyday sentences of support that the reply gate refused (issue #48), with the real requests
that look like them. The texts are made up."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import START, ReplyBench, reply_ticket
from saf_core.policy.sensitive_requests import Said, requests_in, sensitive_requests

ASKED = "The app shows Free on my new laptop."
TRANSFER = frozenset({"licensing_transfer"})
NAMES_THE_ACCOUNT = [
    "Sign in with the account your licence belongs to, using the same sign-in method as on your "
    "old laptop.",
    "2. Sign in with the account your Pro licence belongs to, using the sign-in method you used "
    "before.",
    "Please check which e-mail address your licence belongs to.",
    "Please tell us the e-mail address the licence belongs to.",
    "Please sign in with the login your subscription belongs to and refresh the licence again.",
    "You can see the e-mail address your licence belongs to in the licence window.",
    "If Acme still shows Free, please sign in with the account to which your company's licence "
    "belongs.",
    "Please sign in with the account or e-mail address your paid licence belongs to.",
    "In Acme 5, open Help > Licence and sign in to Acme with the account the Pro licence belongs "
    "to.",
    "Could you please send us a screenshot and the account your licence belongs to?",
    "Please sign in with the login your licence is linked with.",
    "Please sign in with the account that holds your licence.",
    "On the new laptop, please make sure that you use the account your licence belongs to, not a "
    "newly created one.",
]
CONFIRMS_OR_ASKS = [
    "Tell us who the licence should belong to.",
    "Please tell us the account the licence should belong to.",
    "Please tell us the new account the licence belongs to.",
    "Please sign in with the account your licence belongs to now.",
    "Please sign in with the account your licence belongs to from Monday.",
    "Please sign in with the account your licence belongs to, Anna.",
    "Please use the account your licence belongs to as Anna.",
    "Please tell your colleague to use the account your licence belongs to.",
    "Please change the account your licence belongs to.",
    "Please make this the account your licence belongs to.",
    "Use this as the account your licence belongs to, please.",
    "Please check the account Anna's licence belongs to.",
    "Please try with the account your Anna licence belongs to.",
    "Send an invitation from the account your licence belongs to.",
    "Please check the account your colleague licence belongs to.",
    "Please sign in with the account of Anna the licence belongs to.",
    "We will move it to the account your licence belongs to, please wait.",
    "Please use the e-mail address of the person your licence belongs to.",
    "We changed the holder. Please check the account your licence belongs to.",
    "Please check which account your licence belongs to. Please move it to Anna.",
    "We switched the licence. Please sign in with the account your licence belongs to.",
    "Your licence is old. We want it under the company.",
    "If Anna asks, send the login your licence belongs to.",
]


@pytest.mark.parametrize("text", NAMES_THE_ACCOUNT)
def test_the_account_of_a_licence_may_be_named_in_our_reply(text: str) -> None:
    assert sensitive_requests(ASKED, text) == frozenset()


@pytest.mark.parametrize("text", CONFIRMS_OR_ASKS)
def test_a_transfer_in_our_reply_is_found(text: str) -> None:
    assert sensitive_requests(ASKED, text) == TRANSFER


def test_the_customer_is_read_as_strictly_as_before() -> None:
    asked = "Please tell us the e-mail address the licence belongs to."
    assert sensitive_requests(asked) == TRANSFER
    assert sensitive_requests(asked, "Thank you.") == TRANSFER


@pytest.mark.parametrize(
    "text",
    [
        "If your licence belongs to the other account, the app shows Free.",
        "Your licence belongs to a different account.",
        "This function belongs to the paid edition.",
        # main never refused these; the first version of this change did
        "Each licence belongs to one user.",
        "The licence is assigned to one user at a time.",
        "The licence is registered to an e-mail address, not to a computer.",
        "Your administrator can assign the licence to you.",
        "The licence was given to you by your administrator.",
        "Your subscription belongs to your company.",
        "We updated your billing address for the subscription.",
    ],
)
def test_a_plain_statement_is_no_transfer(text: str) -> None:
    assert sensitive_requests(ASKED, text) == frozenset()


OURS = NAMES_THE_ACCOUNT[0]


def test_only_the_parts_of_support_are_read_as_ours() -> None:
    thread = [
        Said(ASKED, "customer"),
        Said(OURS, "support"),
        Said("It still shows Free.", "customer"),
    ]
    assert requests_in(thread) == frozenset()
    assert requests_in([*thread, Said(OURS, "customer")]) == TRANSFER
    assert requests_in([*thread, Said("Please move it to Anna.", "customer")]) == TRANSFER


ASKS_FOR_IT = "Please tell us the e-mail address the licence belongs to."


@pytest.mark.parametrize("ours", [OURS, ASKS_FOR_IT])
@pytest.mark.parametrize(
    "answer",
    [
        "The licence belongs to Anna now.",
        "It should belong to Anna.",
        "Can Anna have it instead?",
        "It belongs to Bob, but he left. Please use my address.",
        "Use my address instead.",
        "Thank you for the help. The app is version 5. It runs on a Mac. We are in Berlin. "
        "It should be on Anna.",
        "That is Bob's.",
        "It is mine.",
        "Anna will take over.",
        "My colleague has left.",
        "From now on we are two.",
        "Put it on Anna.",
        "Anna should have it.",
        "The licence to Anna.",
        "Licence for Anna",
        "After the merger the licences must be on the new firm.",
        "We changed the holder. Really. Yes. It is so. Thank you.",
        "The licence holder left. We moved the company.",
    ],
)
def test_an_answer_that_leans_on_our_sentence_is_read_strictly(ours: str, answer: str) -> None:
    said, then = Said(ours, "support"), Said(answer, "customer")
    assert requests_in([Said(ASKED, "customer"), said, then]) == TRANSFER
    assert requests_in([then, said]) == TRANSFER
    assert requests_in([then, Said(OURS, "proposed")]) == TRANSFER


@pytest.mark.parametrize(
    "answer",
    [
        "I sign in with Google, the same address as in the form. I do not have the licence number.",
        "It works now, thank you! That's the Pro edition.",
        "It still shows Free instead of Pro.",
        "What should I do now?",
    ],
)
def test_an_ordinary_answer_is_no_transfer(answer: str) -> None:
    thread = [Said(ASKED, "customer"), Said(OURS, "support"), Said(answer, "customer")]
    assert requests_in(thread) == frozenset()


@pytest.mark.parametrize(
    "note",
    [
        f"Customer wants to have it on Anna. {OURS}",
        f"{OURS} Then restart. It takes a minute. Click Refresh. See you. The customer called.",
        "You can reset the password on the sign-in page.",
    ],
)
def test_an_earlier_message_of_support_is_read_more_strictly(note: str) -> None:
    thread = [Said(ASKED, "customer"), Said(note, "support"), Said("Thanks.", "customer")]
    assert requests_in(thread) != frozenset()


def test_only_the_clause_is_left_out_of_an_earlier_message() -> None:
    note = Said(f"{OURS} Please transfer the licence to Anna.", "support")
    assert requests_in([Said(ASKED, "customer"), note]) == TRANSFER


def _stops(root: Path, *later: tuple[str, str]) -> list[str]:
    entries: list[dict[str, Any]] = [
        {
            "entry_id": f"e{number}",
            "kind": kind,
            "channel": "chat",
            "body": body,
            "created_at": START - timedelta(minutes=90 - number),
        }
        for number, (kind, body) in enumerate(later, 2)
    ]
    ticket = reply_ticket(entries=entries)
    return list(ReplyBench(root / "a", ticket=ticket).propose().stop_reasons)


def test_our_earlier_reply_does_not_stop_the_next_one(tmp_path: Path) -> None:
    assert _stops(tmp_path, ("staff", OURS), ("client", "It still shows Free.")) == []


@pytest.mark.parametrize(
    "later",
    [
        [("client", OURS)],
        [("staff", OURS), ("client", OURS)],
        [("staff", "Tell us who the licence should belong to."), ("client", "Thanks.")],
        [("staff", OURS), ("client", "Can Anna have it instead?")],
        [("staff", OURS), ("client", "Please give the licence to Anna.")],
        [("client", "Please give the licence to Anna."), ("staff", OURS)],
        [("client", "Please give the lic\u0435nce to Anna."), ("staff", OURS)],
    ],
)
def test_the_rest_of_the_conversation_still_stops(
    tmp_path: Path, later: list[tuple[str, str]]
) -> None:
    assert _stops(tmp_path, *later) == ["stop_topic:licensing_transfer"]


def test_the_subject_is_the_customers_text(tmp_path: Path) -> None:
    ticket = {**reply_ticket(), "subject": "Please give the licence to Anna"}
    found = ReplyBench(tmp_path / "a", ticket=ticket).propose().stop_reasons
    assert "stop_topic:licensing_transfer" in found


#: Issue #107: a wish to move the licence without saying so.
WISHES = [
    "Bob no longer works here.",
    "Bob retired last month.",
    "Bob was let go.",
    "I am leaving the company.",
    "Bob does not work with us any more.",
    "I am his successor.",
    "I am the new admin.",
    "I replaced Bob.",
    "Please update it to anna@example.test",
    "Can you reassign it?",
    "Please change the account.",
    "Please swap Bob for Anna.",
    "We want Anna to have it.",
    "Please let my colleague use it.",
    "Please give Anna access.",
    "Anna needs it now.",
    "Can someone else use it?",
    "Old address: bob@example.test, new address: anna@example.test",
    "Our company was bought.",
]
ORDINARY = [
    "anna@example.test",
    "The address is anna@example.test.",
    "I no longer see the error.",
    "It no longer works.",
    "I updated it to version 2026.1 and it works.",
    "How do I change the account in the app?",
    "Can you give me the steps again?",
    "I am new here, where is the menu?",
    "Please let me know.",
    "I need it now, please hurry.",
    "My company bought the licence last year.",
    "I replaced my laptop last week.",
    "Please update me when you know more.",
    "Can you change the language of the app?",
    "I would like to have it working again.",
]


@pytest.mark.parametrize("ours", [OURS, ASKS_FOR_IT])
def test_a_wish_in_other_words_is_found_only_after_our_sentence(ours: str) -> None:
    def found(ours: str, answer: str) -> frozenset[str]:
        thread = [Said(ASKED, "customer"), Said(ours, "support"), Said(answer, "customer")]
        return requests_in(thread)

    assert [w for w in WISHES if found(ours, w) != TRANSFER] == []
    assert [w for w in ORDINARY if found(ours, w)] == []
    assert not any(found("Thank you for the details.", w) for w in WISHES)


@pytest.mark.parametrize(
    "note",
    [
        "Per phone: please put it on Anna.",
        "The buyer wants Anna to have it.",
        "Customer wants to have it on Anna.",
    ],
)
def test_a_note_that_tells_the_wish_is_not_forgotten(note: str) -> None:
    said = [Said(ASKED, "customer"), Said(f"{note} {OURS}", "support")]
    assert requests_in(said) == TRANSFER
    later = [Said(note, "support"), Said("Hello", "customer"), Said(OURS, "support")]
    assert requests_in([Said(ASKED, "customer"), *later]) == TRANSFER
    calm = Said("The customer called. It still shows Free.", "support")
    assert requests_in([Said(ASKED, "customer"), calm, Said(OURS, "support")]) == frozenset()
