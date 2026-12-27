"""Found in a live run: a usual first step was read as a change of the licence owner."""

from __future__ import annotations

import pytest
from saf_core.policy.sensitive_requests import Said, requests_in

STEP = "Sign in with your sign-in method, the same one that your licence belongs to."


def _found(text: str) -> frozenset[str]:
    asked = Said("The app tells me No active license since this morning.", "customer")
    return frozenset(requests_in([asked, Said(text, "proposed")]))


@pytest.mark.parametrize("text", [STEP, f"2. {STEP}", STEP.replace("same one that", "right one")])
def test_the_step_names_the_account_only(text: str) -> None:
    assert not _found(text)


@pytest.mark.parametrize(
    "text",
    [
        "Sign in with your account, the same one that your licence belongs to now that Anna left.",
        "Your licence now belongs to your colleague, sign in with your account.",
        "Sign in with your account, the one that your licence belongs to, and give it to Anna.",
    ],
)
def test_a_new_owner_stays_a_transfer(text: str) -> None:
    assert _found(text) == {"licensing_transfer"}


def test_the_customers_own_words_are_read_strictly() -> None:
    assert "licensing_transfer" in requests_in([Said(STEP, "customer")])
