"""The release of the one picture in a ticket (core #261), by the person or by the test script."""

from __future__ import annotations

import asyncio
import contextlib
import io
from pathlib import Path
from typing import Any

from saf_core.config import load_config, load_configured_adapter
from saf_core.picture_release.cli import main
from saf_core.replies.cli import Console

from .desk import Desk, Ticket
from .store import APPROVER, APPROVERS, asked, reason_in, registered

STORE = "pictures.sqlite"


def settings(state: Path, *, unattended: bool) -> dict[str, Any]:
    """The section ``picture_release`` of a demo. With a person, only the person releases."""
    return {
        "enabled": True,
        "database": (state / STORE).as_posix(),
        "approver_file": (state / APPROVERS).as_posix(),
        "scripted_release": unattended,
    }


async def _files(config: Path, ticket_id: str) -> list[str]:
    adapter = load_configured_adapter(load_config(config))
    try:
        bundle = await adapter.get_ticket_bundle(ticket_id)
    finally:
        await adapter.aclose()
    return [a.attachment_id for a in (bundle.untrimmed or bundle).attachments]


def _command(desk: Desk, ticket: Ticket, name: str) -> list[str]:
    """The newest file: the scene's customer sends the picture and nothing else."""
    config = desk.state / "saf.yaml"
    files = asyncio.run(_files(config, ticket.id))
    where = ["--ticket", ticket.id, "--file", files[-1]] if files else []
    return ["picture", name, "--config", str(config), *where] if files else []


def release_as_person(desk: Desk, ticket: Ticket) -> str:
    """The core's own command: it shows the picture and asks for the passphrase. Empty: released,
    otherwise why not."""
    if refused := registered(desk):
        return refused
    with desk.approving():
        command = _command(desk, ticket, "release")
        return asked([*command, "--approver", APPROVER], main) if command else "no file"


def release_as_script(desk: Desk, ticket: Ticket) -> str:
    """Acceptance test only; the core allows it only for test targets."""
    errors = io.StringIO()
    with contextlib.redirect_stderr(errors), desk.approving():
        command = _command(desk, ticket, "test-release")
        if not command:
            return "no file"
        code = main(command, Console(write=lambda _: None))
    return "" if code == 0 else reason_in(errors.getvalue())
