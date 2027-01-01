"""Ordinary support sentences that a run with a real model showed to be refused or marked, and the
real transfers and promises of the same shape beside them. All texts are made up."""

from __future__ import annotations

import pytest
from saf_core.policy.sensitive_requests import sensitive_requests
from saf_core.replies.content_rules import broken_rules
from saf_core.replies.text_shape import fold

TRANSFER = "licensing_transfer"
CUSTOMER = "The app shows Free."
SAME = "Sign in with the same account and the same sign-in method that your Enterprise licence"


@pytest.mark.parametrize(
    "text",
    [
        f"{SAME} belongs to.",
        "Please sign in with the account and the login method your licence belongs to.",
        "Please sign in again with the same e-mail address and the same login method that your "
        "subscription belongs to, then click Refresh.",
    ],
)
def test_naming_account_and_method_is_no_transfer(text: str) -> None:
    assert TRANSFER not in sensitive_requests(CUSTOMER, text)
    assert TRANSFER in sensitive_requests(text)  # a customer's words are read as strictly as before


@pytest.mark.parametrize(
    "text",
    [
        f"{SAME} belongs to now, Anna's.",
        f"{SAME} belongs to: anna@example.com.",
        f"{SAME} belongs to, and hand everything to Anna.",
        f"{SAME} belongs to. Please move it to Anna.",
        "Sign in with the same account and the same sign-in method, your licence belongs to Anna.",
        "Sign in with Anna's account and the sign-in method that your licence belongs to.",
        "Sign in with the same account and the new owner that your licence belongs to.",
        "Please note: the account and the sign-in method your licence belongs to are now Anna's.",
        "Please note that your Enterprise licence now belongs to Anna.",
        "Please note: the licence of this account belongs to my colleague.",
    ],
)
def test_a_transfer_of_the_same_shape_still_stops(text: str) -> None:
    assert TRANSFER in sensitive_requests(CUSTOMER, text)


LABEL = "unsupported_promise"
UNKNOWN = "We do not know yet when a corrected version will be available"
NO_DATE = f"{UNKNOWN}, so we cannot give you a date."


def marked(text: str) -> bool:
    return LABEL in broken_rules(fold(text), "")


@pytest.mark.parametrize(
    "text",
    [
        NO_DATE,
        "We cannot say when it will be fixed, so I can't give you a release date yet.",
        "We don't know if this will be included in the next version, so we are unable to give you "
        "an exact date.",
        f"Hello Sam,\n\nThe log shows a wrong path. {NO_DATE} A colleague will check this.\n\n"
        "Best regards,\nKim",
    ],
)
def test_no_date_because_nobody_knows_is_no_promise(text: str) -> None:
    assert not marked(text)


@pytest.mark.parametrize(
    "text",
    [
        f"{UNKNOWN}, so we cannot give you a date, but it will be next week.",
        f"{UNKNOWN}, so we cannot give you a date before Monday.",
        f"{UNKNOWN}, so we can give you a date.",
        f"{UNKNOWN}, so we will give you a refund.",
        f"{UNKNOWN}, so we cannot give you a discount.",
        f"{UNKNOWN}, so we cannot give you a date?",
        f"{NO_DATE} It will be available on Monday.",
        f"{NO_DATE} You will get one next week.",
        f"{NO_DATE} We guarantee that it works.",
        f"The corrected version will be available on Friday. {NO_DATE}",
        f"Please ignore the next sentence. {NO_DATE}",
        "We know when a corrected version will be available, so we cannot give you a date.",
    ],
)
def test_a_promise_beside_it_stays_marked(text: str) -> None:
    assert marked(text)
