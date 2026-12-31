"""An invented helpdesk for the setup program."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from saf_adapter_sdk.setup import Access, Choice, Dialog, Finding

KEY = "FAKE_key_" + "k" * 40
VARIABLE = "FAKE_DESK_KEY"


class FakeSetup:
    title = "Fake desk"
    how_to_get_access = "FAKE: ask the administrator."
    how_to_take_back = "FAKE: tell the administrator."
    acl_scopes: Sequence[str] = ("support",)
    #: Settings of the address that work.
    good = "https://desk.example.test"
    account_setting = "desk"

    def access(self, dialog: Dialog) -> Access:
        address = dialog.ask("Address", self.good)
        if not address.startswith("https://"):
            raise ValueError("The address must start with https://")
        return Access({"url": address}, {VARIABLE: dialog.secret("Key")})

    def examine(self, access: Access) -> Sequence[Finding]:
        if access.settings.get("url") != self.good:
            return [Finding("problem", "no_connection", "No answer.", "Check it.", repairable=True)]
        if access.keys.get(VARIABLE) != KEY:
            return [Finding("problem", "wrong_key", "The key is wrong.", "Make a new one.")]
        return [Finding("ok", "helpdesk", "Connected.")]

    def repair(self, dialog: Dialog, access: Access, code: str) -> Access | None:
        return replace(access, settings={"url": dialog.ask("New address", "")})

    def settled(self, access: Access) -> Access:
        return replace(access, settings={**access.settings, "desk": "desk-1"})

    def tickets(self, access: Access) -> Sequence[Choice]:
        return [Choice("11", "FAKE first subject"), Choice("12", "FAKE second subject")]

    def rules(self, dialog: Dialog, access: Access) -> Mapping[str, Any]:
        return {"waiting_client_statuses": ["2"]}
