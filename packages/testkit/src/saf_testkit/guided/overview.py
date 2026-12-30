"""What the program itself knows at the end: who is needed, and who may approve what."""

from __future__ import annotations

import contextlib
import io
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from saf_core.reliability import cli
from saf_core.replies import cli as reply_cli

NOBODY = "No ticket needs a person."


def report(state: Path) -> dict[str, Any]:
    """The answer of ``saf-cli health``; ``error`` if it cannot check."""
    out, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
        cli.main(["health", "--config", str(state / "saf.yaml")])
    found: dict[str, Any] = json.loads(out.getvalue() or errors.getvalue() or "{}")
    return found


def lines(found: dict[str, Any]) -> list[str]:
    if "needs_a_person" not in found:
        return [f"The check did not work: {found.get('error', 'no answer')}"]
    cases = found["needs_a_person"]
    shown = [
        f"Ticket {one['ticket_id'] or 'unknown'}: {one['reason'].replace('_', ' ')}. "
        f"Settle it with: {one['settle_with']}"
        for one in cases
    ]
    approvals = found.get("approvals")
    if approvals:
        shown += ["Approvals of the last 7 days (below five: too few to show):"]
        shown += [f"  {kind.replace('_', ' ')}: {_short(n)}" for kind, n in approvals.items()]
    return shown if cases else [NOBODY, *shown]


def _short(number: Any) -> str:
    if not isinstance(number, dict):
        return str(number)
    return ", ".join(f"{name.replace('_', ' ')} {_short(value)}" for name, value in number.items())


def approvers(state: Path, main: Callable[..., int] = reply_cli.main) -> list[str]:
    """Who may approve what, as ``saf-cli reply approvers`` says it."""
    written: list[str] = []
    with contextlib.redirect_stderr(io.StringIO()):
        main(
            ["reply", "approvers", "--config", str(state / "saf.yaml")],
            reply_cli.Console(write=written.append),
        )
    return [_person(one) for one in json.loads("".join(written) or "[]")]


def _person(one: dict[str, Any]) -> str:
    rights = ", ".join(right.replace("_", " ") for right in one["may"]) or "nothing yet"
    return f"{one['approver']}: {rights}"
