"""What a connector tells the setup program about its helpdesk (package ``saf-setup``).

A connector offers this as an entry point, so the setup program names no helpdesk:

    [project.entry-points."saf.setups"]
    <name> = "<plugin_package>.setup:Setup"
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

SETUPS_GROUP = "saf.setups"

Level = Literal["ok", "warning", "problem"]


@dataclass(frozen=True)
class Finding:
    """One result of an examination. ``code`` goes to the log; ``text`` and ``advice`` only to the
    person at the keyboard, because they may name an address of the helpdesk."""

    level: Level
    code: str
    text: str
    advice: str = ""
    #: ``HelpdeskSetup.repair`` can do something about it.
    repairable: bool = False

    def __post_init__(self) -> None:
        if self.level != "ok" and not self.advice:
            raise ValueError(f"finding {self.code!r}: say what the person can do next")


class HelpdeskError(RuntimeError):
    """A request during the setup failed although the examination was good."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.code)
        self.finding = finding


@dataclass(frozen=True)
class Access:
    """How to reach the helpdesk. The keys are never written into a settings file."""

    #: Settings of the connector (``adapter.settings`` in ``saf.yaml``).
    settings: Mapping[str, Any]
    #: Environment variable -> key.
    keys: Mapping[str, str] = field(repr=False)


@dataclass(frozen=True)
class Choice:
    """One line of a list from which the person chooses. ``label`` is never logged."""

    value: str
    label: str


class Dialog(Protocol):
    """The person at the keyboard."""

    def say(self, text: str) -> None: ...

    def ask(self, question: str, default: str = "") -> str: ...

    def secret(self, question: str) -> str: ...

    def confirm(self, question: str, *, default: bool = False) -> bool: ...

    def choose(self, question: str, choices: Sequence[Choice]) -> list[str]: ...


class HelpdeskSetup(Protocol):
    """Everything that only one helpdesk knows. No method writes to the helpdesk."""

    #: Name of the helpdesk, as people write it.
    title: str
    #: For a person: what an administrator does to get the access. No key, no address.
    how_to_get_access: str
    #: For a person: what an administrator does afterwards so that the key works no longer.
    how_to_take_back: str
    #: Access scopes that the agent gets.
    acl_scopes: Sequence[str]
    # Optional: ``shows_keys_again = True`` if the helpdesk shows a key at any time. Then ``doctor``
    # never stores a new key that ``examine`` refuses.
    # Optional: ``account_setting``, the name of the setting that says which account it is, if the
    # answers of ``rules`` fit only that account.

    def access(self, dialog: Dialog) -> Access:
        """Ask for address and key. ``ValueError`` with a text for the person if unusable."""
        ...

    def examine(self, access: Access) -> Sequence[Finding]:
        """Try the access. Expected failures are findings, not exceptions."""
        ...

    def repair(self, dialog: Dialog, access: Access, code: str) -> Access | None:
        """Solve one finding, alone or with the person. ``None``: nothing could be done."""
        ...

    def settled(self, access: Access) -> Access:
        """The access as it is stored: bound to exactly the helpdesk that was just examined."""
        ...

    def tickets(self, access: Access) -> Sequence[Choice]:
        """The newest tickets that the key can see. ``HelpdeskError`` if they cannot be read:
        an empty list means that there is none."""
        ...

    def rules(self, dialog: Dialog, access: Access) -> Mapping[str, Any]:
        """Entries for the policy file that depend on the helpdesk, such as its waiting states."""
        ...
