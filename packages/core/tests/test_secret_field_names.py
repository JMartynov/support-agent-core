"""Which names of form fields say that the value is a secret (issue #141)."""

from __future__ import annotations

import pytest
from saf_core.guardrails.rule_text import names_a_secret


@pytest.mark.parametrize(
    "name",
    [
        "Password", "admin_password", "adminPassword", "Password (admin) *", "Login (password)",
        "password2", "Passwort", "WLAN-Passwort", "Kundenkennwort", "Passwo\u0308rter", "PIN",
        "customerPin", "Passcode", "API key", "api_key", "apiKey", "APIKey", "API-Schlüssel",
        "Access token", "Zugangsdaten",
    ],
)  # fmt: skip
def test_a_secret(name: str) -> None:
    assert names_a_secret(name) and names_a_secret("entry", name)


@pytest.mark.parametrize(
    "name",
    [
        "Keyboard layout", "Key account", "Key", "Postal code", "Shipping address", "Spinner",
        "Order number", "Opinion", "Passenger", "Product key features", "",
    ],
)  # fmt: skip
def test_no_secret(name: str) -> None:
    assert not names_a_secret(name)
