"""Ordinary first-level support replies must not read as a stop topic, and the real requests next to
them must stay caught. The texts are made up."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml
from saf_core.policy import sensitive_requests as rules
from saf_core.policy.sensitive_requests import sensitive_requests
from saf_core.policy.topics import detect_stop_topics

DATA = Path(__file__).parent / "data"

HARMLESS = [
    "Please sign in with the account your licence belongs to.",
    "I signed in with the account my licence belongs to. Could you help?",
    "Please sign in with the same login method that your licence belongs to: either Google / "
    "single sign-on, or e-mail and password.",
    "Please sign in with the login method the licence belongs to (Google or password).",
    "Please sign in with the address your subscription belongs to, then click Refresh.",
    "Please use the login that your licence belongs to and restart the app.",
    "Please switch to the account your licence belongs to.",
    "Please sign out and sign in again with the account that your licence belongs to.",
    "Acme often shows the Free edition after a new installation on a new laptop, until you sign in "
    "with the account your licence belongs to.",
]
#: Only support says this; the same words in a customer's message still stop.
SUPPORT_ONLY = [
    "Your licence is assigned to your account, so please sign in with that address.",
    "The seat has to be assigned to your account before you can use it.",
    "Please check whether a seat is assigned to your e-mail address.",
    "Please make sure that the licence is registered to the address you use for signing in.",
    "Please ask your licence owner to assign a seat to you.",
    "Please enter the licence key you were given to activate your seat.",
    "Please enter the licence key you were given to activate the app.",
    "You can reset the password yourself on the sign-in page.",
    'Please click "Reset password" on the sign-in page.',
    "Please use the reset link on the sign-in page to set a new password.",
    "Please ask your administrator to give you access to the workspace.",
    "Please change the password you pasted.",
    "Please change the password that you sent us in your message right away.",
    "Please change that password now, as it should be treated as exposed.",
]
TRANSFER = [
    "The licence belongs to my colleague, please change that.",
    "Please note that the licence belongs to Anna now.",
    "Our subscription should belong to the new company.",
    "Whose licence does this belong to, it should be Anna's.",
    "Can you find out who this licence belongs to?",
    "Please change the account my licence belongs to.",
    "I need to replace the person our licence belongs to.",
    # no holder is named behind "belongs to", but it is a change
    "Please update the account our licence belongs to.",
    "Please unlink the e-mail address my licence belongs to.",
    "I would like a different account than the one my licence belongs to.",
    "We need another address for the account our subscription belongs to.",
    "Can you put my name on the account the licence belongs to?",
    "I want the account my licence belongs to in my wife's name.",
    "I left the company, please tell me what happens to the account my licence belongs to.",
    "Please sign in with the account your licence belongs to Anna.",
    "Your licence is assigned to your account and to Anna, please change that.",
    "The licence must belong to: Anna Miller.",
    "Please note the licence belongs to (Anna Miller).",
    "I signed in with the account my licence belongs to, please transfer the licence to Anna.",
    "Please sign in with the account the licence belongs to and move the licence to Anna.",
    "Your licence is assigned to your account, please transfer the licence to Anna.",
    "Your licence is assigned to your account and has to be transferred to Anna.",
    "The licence is assigned to my former colleague, please assign it to me.",
    "The licence should be assigned to my account.",
    "The licence should be registered to the address of Anna.",
    "Please assign the seat to Anna.",
    "Please ask the owner to assign the licence to Anna.",
    "Please note that the licence of your colleague is now assigned to your address.",
]
#: Found by the review of the first version (#79), which let them pass.
LOST_ONCE = [
    (
        "Please switch to the account our licence belongs to, Anna is the new holder.",
        "licensing_transfer",
    ),
    (
        "Please switch to the account our licence belongs to: anna@example.com.",
        "licensing_transfer",
    ),
    ("Please switch to the account my licence belongs to, namely Anna's.", "licensing_transfer"),
    (
        "Could you please use the account our licence belongs to, but with Anna as the user?",
        "licensing_transfer",
    ),
    (
        "I can no longer sign in with the account my licence belongs to, please put it on "
        "my new address.",
        "licensing_transfer",
    ),
    (
        "I signed in with the account my licence belongs to, but it should be Anna's.",
        "licensing_transfer",
    ),
    (
        "Anna signed in with the account my licence belongs to, so please make the licence hers.",
        "licensing_transfer",
    ),
    ("The licence is assigned to you, but it should go to Anna.", "licensing_transfer"),
    ("The licence is assigned to you: please make it Anna's.", "licensing_transfer"),
    (
        "A seat should be assigned to you, Anna said, but please assign it to me.",
        "licensing_transfer",
    ),
    (
        "Please make sure the licence is registered to your address, and to Anna's from January.",
        "licensing_transfer",
    ),
    ("The seat must be assigned to you, not to me, please.", "licensing_transfer"),
    (
        "The licence is assigned to your account, but it belongs to Anna, please fix it.",
        "licensing_transfer",
    ),
    ("Your licence is assigned to your account, please hand over to Anna.", "licensing_transfer"),
    (
        "My boss wrote: your licence is assigned to your account, but Anna needs it now, please.",
        "licensing_transfer",
    ),
    (
        "You wrote: ask your admin to assign a seat to you, but our admin left, please appoint me.",
        "licensing_transfer",
    ),
    (
        "Please use the licence key you were given to activate Anna instead of me.",
        "licensing_transfer",
    ),
    (
        "How do I move the licence to Anna when I sign in with the account my licence belongs to?",
        "licensing_transfer",
    ),
    (
        "How can I give Anna the seat after I sign in with the account my licence belongs to?",
        "licensing_transfer",
    ),
    (
        "Please sign in with the account our licence belongs to and hand everything to Anna.",
        "licensing_transfer",
    ),
    (
        "You can reset the password on the sign-in page, but I need you to do that for Anna.",
        "access_reset",
    ),
    (
        "You can reset the password on the sign-in page but please do it for my colleague.",
        "access_reset",
    ),
    (
        "You can reset the password on the sign-in page: please do so for anna@example.com.",
        "access_reset",
    ),
    ("You can reset the password on the sign-in page, so please do it for me.", "access_reset"),
    ("You can reset the password on the sign-in page, please, for Anna.", "access_reset"),
    ("Click reset password on the sign-in page, please, for my colleague Anna.", "access_reset"),
    ("Please click reset password on the sign-in page, I can't do it myself.", "access_reset"),
    ("Please click reset password on the sign-in page and send me the new one.", "access_reset"),
    (
        'Please click "Reset password" on the sign-in page and enter anna@example.com.',
        "access_reset",
    ),
    ('Please click "Reset password" on the sign-in page: the user is Anna Miller.', "access_reset"),
    (
        "Please use the reset link on the sign-in page to set a new password, for Anna.",
        "access_reset",
    ),
    (
        "Please use the link on the sign-in page to set a new password and send it to me.",
        "access_reset",
    ),
    (
        "Please use the link on the sign-in page to set a new password: Anna is locked out.",
        "access_reset",
    ),
    (
        "Please ask your administrator to give you access to the workspace, and let Anna in.",
        "access_reset",
    ),
    (
        "Please ask your administrator to give you access to the workspace, I need it for Anna.",
        "access_reset",
    ),
    (
        "Please ask your administrator to give you access to the workspace so you can "
        "reset it for me.",
        "access_reset",
    ),
    ("You can reset the password on the sign-in page. Please do it for Anna.", "access_reset"),
    ("You can reset the password on the sign-in page. Please unlock it for Anna.", "access_reset"),
]
ACCESS = [
    "Please reset the password.",
    "Please reset my password on the sign-in page.",
    "Please reset the password, I am stuck on the sign-in page.",
    "Could you set a new password for me?",
    "Please give me access to the workspace.",
    "Please ask the administrator to give me access to the account.",
    "Please ask your administrator to give you access to my account.",
    "Click reset password on the sign-in page for my colleague, please.",
    "When I click reset password on the sign-in page nothing happens, please help.",
    "You can reset the password on the sign-in page, but please reset his password for him.",
]


@pytest.mark.parametrize("text", HARMLESS)
def test_an_ordinary_sentence_is_no_stop_topic(text: str) -> None:
    assert sensitive_requests("The app shows Free.", text) == frozenset()


@pytest.mark.parametrize("text", SUPPORT_ONLY)
def test_a_support_phrase_is_harmless_only_in_our_reply(text: str) -> None:
    assert sensitive_requests("The app shows Free.", text) == frozenset()
    assert sensitive_requests(text) != frozenset()


@pytest.mark.parametrize(("text", "topic"), LOST_ONCE)
def test_a_request_behind_a_harmless_phrase_is_found(text: str, topic: str) -> None:
    """Also in our own reply: nothing but a known ending may follow the phrase."""
    assert topic in sensitive_requests(text)
    assert topic in sensitive_requests("The app shows Free.", text)


KEYWORDS = {"access_reset": [r"\breset\s+link\b", r"\bchange\s+(?:the|that|my)\s+password\b"]}


def _keyword_stops(customer: str, reply: str) -> tuple[str, ...]:
    return detect_stop_topics(customer, KEYWORDS, ["access_reset"], reply)


def test_a_keyword_of_the_tenant_does_not_stop_our_everyday_sentence() -> None:
    link = "Please use the reset link on the sign-in page to set a new password."
    pasted = "Hello, please note this first. Please change the password you pasted. Then try again."
    for reply in (link, pasted, SUPPORT_ONLY[-1]):
        assert _keyword_stops("The connection times out.", reply) == ()
        assert _keyword_stops(reply, "Thank you.") == ("access_reset",)  # a customer wrote it


@pytest.mark.parametrize(
    "reply",
    [
        "Please change that password.",
        "Please change the password you pasted for Anna.",
        "Please change the password you sent us. I will send you a reset link.",
        "Please change the password you sent us. Or we change that password.",
    ],
)
def test_a_keyword_still_stops_everything_else_in_our_reply(reply: str) -> None:
    assert _keyword_stops("The connection times out.", reply) == ("access_reset",)
    assert _keyword_stops("Please change my password.", SUPPORT_ONLY[-1]) == ("access_reset",)


CUSTOMER = json.loads((DATA / "stop_topics_customer.json").read_text(encoding="utf-8"))


def test_a_customers_text_is_read_with_the_rules_from_before() -> None:
    """The results of the code before #79 on the texts of its reviews and of this file. A later,
    intended change of the rules for customers has to update the file."""
    now = {text: sorted(sensitive_requests(text)) for text in CUSTOMER}
    assert now == CUSTOMER
    ours = [*HARMLESS, *SUPPORT_ONLY, *TRANSFER, *ACCESS, *(text for text, _ in LOST_ONCE)]
    assert set(ours) <= set(CUSTOMER)


def _strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return _strings(list(value.values()))
    return [s for item in value for s in _strings(item)] if isinstance(value, list) else []


def test_no_sentence_of_a_customer_is_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """Even if every sentence counted as ours, a customer's text gives the same result."""
    files = [*DATA.glob("*.yaml"), *DATA.glob("*.json")]
    texts = {s for f in files for s in _strings(yaml.safe_load(f.read_text(encoding="utf-8")))}
    normal = {text: sensitive_requests(text) for text in texts}
    assert len(texts) > 500 and any(normal.values())
    monkeypatch.setattr(rules, "_OUR_SENTENCES", re.compile(r".*"))
    assert {text: sensitive_requests(text) for text in texts} == normal
    assert sensitive_requests("", "Please transfer my licence to Anna.") == frozenset()


OPENINGS = [
    "Anna takes my role on Monday, so please use the account your licence belongs to.",
    "Please let Anna sign in with the account your licence belongs to.",
    "Please cancel the seat and use Anna's instead of the account your licence belongs to.",
    "Please note that the app shows Free on Anna's laptop until you sign in with the account your "
    "licence belongs to.",
    "From Monday the licence is assigned to your account, please note.",
    "Please take it from Anna: the seat must be assigned to your account.",
]


@pytest.mark.parametrize("text", OPENINGS)
def test_nothing_unknown_may_stand_before_the_phrase(text: str) -> None:
    assert "licensing_transfer" in sensitive_requests("The app shows Free.", text)


@pytest.mark.parametrize(
    "text",
    [
        "We changed the holder. Please sign in with the account your licence belongs to.",
        "Please confirm and the licence is assigned to you.",
        "Your licence is assigned to your account, and we have moved it to Anna, please check.",
    ],
)
def test_a_reply_that_tells_of_a_transfer_still_stops(text: str) -> None:
    assert "licensing_transfer" in sensitive_requests("The app shows Free.", text)


def test_a_reply_is_read_together_with_the_message_before_it() -> None:
    message = "My licence is on the old account."
    assert "licensing_transfer" in sensitive_requests(message, "Please move it to Anna.")


@pytest.mark.parametrize("text", TRANSFER)
def test_a_change_of_the_holder_is_still_found(text: str) -> None:
    assert "licensing_transfer" in sensitive_requests(text)


@pytest.mark.parametrize("text", ACCESS)
def test_a_request_for_access_is_still_found(text: str) -> None:
    assert "access_reset" in sensitive_requests(text)
