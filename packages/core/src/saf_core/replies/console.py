"""The terminal of a person, and whose installation this is. Used by every approver's command."""

from __future__ import annotations

import getpass
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from ..config import SafConfig
from ..models import AuthContext
from .models import ReplyRefused
from .screen import MIN_COLUMNS
from .terminal import columns, is_terminal


class UsageError(Exception):
    pass


@dataclass(frozen=True)
class Console:
    """The terminal, replaceable in tests."""

    interactive: Callable[[], bool] = is_terminal
    passphrase: Callable[[str], str] = getpass.getpass
    write: Callable[[str], None] = print
    ask: Callable[[str], str] = input
    columns: Callable[[], int | None] = columns

    def require_person(self) -> None:
        if not self.interactive():
            raise ReplyRefused("needs_an_interactive_terminal")

    def require_width(self) -> None:
        """In a narrow window a text could imitate the lines of the screen."""
        width = self.columns()
        if width is None or width < MIN_COLUMNS:
            found = f"has {width} columns" if width else "does not tell its width"
            self.write(
                f"This window {found}. Approving needs at least {MIN_COLUMNS} columns, so that no "
                "line is broken. Nothing was sent. Use a wider window and start again."
            )
            raise ReplyRefused("terminal_too_narrow" if width else "terminal_width_unknown")


def identity(config: SafConfig) -> tuple[AuthContext, Path]:
    """Tenant, scopes and database of the ``mcp`` section, which the preparing server uses too."""
    section = (config.model_extra or {}).get("mcp")
    if not isinstance(section, Mapping) or not section.get("tenant_id"):
        raise UsageError("saf.yaml needs an 'mcp' section with tenant_id")
    scopes = tuple(str(s) for s in section.get("acl_scopes") or ())
    auth = AuthContext(tenant_id=str(section["tenant_id"]), acl_scopes=scopes)
    return auth, config.base_dir / str(section.get("database", "saf_mcp.sqlite"))
