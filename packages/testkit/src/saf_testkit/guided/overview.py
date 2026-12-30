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
    """The answer of ``saf-cli health`` with its ``exit`` code: 0 only if it could check all."""
    out, errors = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(errors):
        code = cli.main(["health", "--config", str(state / "saf.yaml")])
    found: dict[str, Any] = json.loads(out.getvalue() or errors.getvalue() or "{}")
    return {**found, "exit": code}


def all_clear(found: dict[str, Any]) -> bool:
    """An empty list alone says nothing: a part of the check may have failed."""
    nothing = found.get("needs_a_person") == [] and not found.get("problems")
    return nothing and found["exit"] == 0


def lines(found: dict[str, Any]) -> list[str]:
    if all_clear(found):
        return [NOBODY, *_approvals(found)]
    shown = [line for one in found.get("needs_a_person", []) for line in _case(one)]
    problems = ", ".join(str(name).replace("_", " ") for name in found.get("problems") or ())
    if problems:
        shown.append(f"Look at this: {problems}.")
    if not shown:
        shown.append(f"The check did not work: {found.get('error', 'no answer')}")
    return [*shown, *_approvals(found)]


def _case(one: dict[str, Any]) -> list[str]:
    ticket = one["ticket_id"] or "unknown"
    return [
        f"Ticket {ticket}: {one['reason'].replace('_', ' ')}. Settle it with:",
        f"    {one['settle_with']}",
    ]


def _approvals(found: dict[str, Any]) -> list[str]:
    kinds = found.get("approvals") or {}
    shown = [f"  {kind.replace('_', ' ')}: {_short(number)}" for kind, number in kinds.items()]
    return ["Approvals of the last 7 days (below five: too few to show):", *shown] if shown else []


def _short(number: Any) -> str:
    if not isinstance(number, dict):
        return str(number)
    return ", ".join(f"{name.replace('_', ' ')} {_short(value)}" for name, value in number.items())


def approvers(state: Path, main: Callable[..., int] = reply_cli.main) -> list[str]:
    """Who may approve what, as ``saf-cli reply approvers`` says it."""
    written: list[str] = []
    with contextlib.redirect_stderr(io.StringIO()):
        code = main(
            ["reply", "approvers", "--config", str(state / "saf.yaml")],
            reply_cli.Console(write=written.append),
        )
    if code != 0:
        return ["The list of approvers could not be read."]
    return [_person(one) for one in json.loads("".join(written))] or ["Nobody is registered yet."]


#: Rights that stand for a whole group.
_GROUPS = {"change:every": "change every ticket field", "confirm:every": "confirm every doubt"}


def _person(one: dict[str, Any]) -> str:
    whole = tuple(right.removesuffix("every") for right in one["may"] if right in _GROUPS)
    rest = [right for right in one["may"] if right in _GROUPS or not right.startswith(whole)]
    named = [_GROUPS.get(right, right.replace("_", " ")) for right in rest]
    return f"{one['approver']}: {', '.join(named) or 'nothing yet'}"
