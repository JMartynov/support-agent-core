"""``saf-cli picture ...``: a person releases exactly one picture of a ticket for Claude (#261).

``release`` needs a person: an interactive terminal, a look at the picture and the passphrase of an
approver (registered here or with ``saf-cli reply register``). There is no option to pass the
passphrase and no "yes" flag. ``test-release`` stands in for the person in unattended tests: only
when configured, and only for test targets. ``withdraw`` and ``list`` need nobody.

Exit codes: 0 done, 1 refused, 2 usage or configuration error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn

from saf_adapter_sdk import AdapterError, AdapterRegistryError
from saf_storage_sqlite import init_db

from ..config import SafConfig, load_config, load_configured_adapter
from ..reliability.audit_trail import AuditTrailWriter
from ..reliability.ledger import utc_clock
from ..replies.approvers import SCRIPTED_ID, ApproverFile
from ..replies.cli import (
    ApproverDesk,
    Console,
    UsageError,
    identity,
    register,
    same_settings,
    show,
    unlock,
)
from ..replies.models import ReplyRefused
from ..replies.screen import field_lines
from .config import PictureReleaseConfig, load_picture_release_config
from .desk import DECISION_TYPE, Look, ReleaseDesk
from .store import Release, ReleaseStore
from .viewing import folder_of, open_in_viewer, sweep, view_copy

Opener = Callable[[Path], None]
_HIDDEN = (
    "Comments, camera data, place and colour profile are taken out of the copy; Claude gets",
    "this same file. Nothing in the picture itself is masked: do not release it if it shows a",
    "password, a key, or personal data that Claude does not need.",
)
_TRANSPARENT = (
    "",
    "WARNING: this picture can have transparent parts. Your viewer may hide something there",
    "that Claude sees. If you are not sure, stop and type the error text into the chat.",
)


def build_desk(config: SafConfig, pictures: PictureReleaseConfig) -> ReleaseDesk:
    auth, database = identity(config)
    store = ReleaseStore(pictures.database, pictures.retention_days)
    audit = AuditTrailWriter(init_db(database))
    return ReleaseDesk(load_configured_adapter(config), auth, pictures, store, audit, utc_clock)


def look_lines(look: Look, path: Path) -> list[str]:
    """Every value from the ticket is framed, so it cannot imitate a line of this module."""
    picture = look.fetched.picture
    other = [] if look.number == look.ticket_id else field_lines("Ticket id", look.ticket_id)
    target = "TEST (test system and test recipient)" if look.basis else "LIVE CUSTOMER"
    return [
        "Release ONE picture for Claude",
        *field_lines("Ticket", look.number),
        *other,
        *field_lines("File name", look.filename),
        *field_lines("File id", look.file_id),
        f"Type      {picture.kind.upper()}, {picture.width} x {picture.height} pixels",
        f"Size      {look.fetched.size} bytes",
        f"SHA-256   {look.fetched.sha256}",
        f"Target    {target}",
        "",
        "Look at the picture first:",
        f"  {path}",
        *_HIDDEN,
        *(_TRANSPARENT if picture.transparent else ()),
    ]


class _Commands:
    def __init__(
        self, config: SafConfig, args: argparse.Namespace, console: Console, opener: Opener
    ) -> None:
        self.config, self.args, self.console, self.opener = config, args, console, opener
        self.pictures = load_picture_release_config(config)
        # A release can be withdrawn also after the feature was switched off.
        if not self.pictures.enabled and args.command not in ("list", "withdraw"):
            raise ReplyRefused("picture_release_not_configured")
        self.approvers = ApproverDesk(
            config, ApproverFile(self.pictures.approver_file), console, DECISION_TYPE
        )

    def run(self) -> int:
        sweep(folder_of(self.pictures.database), self.pictures.review_ttl_sec)
        if self.args.command == "register":
            return register(self.approvers, self.args.approver, self.args.by)
        return asyncio.run(self._with_desk())

    async def _with_desk(self) -> int:
        desk = build_desk(self.config, self.pictures)
        desk.store.purge(desk.now())
        actions: dict[str, Callable[[ReleaseDesk], Awaitable[int]]] = {
            "release": self._release,
            "test-release": self._test_release,
            "list": self._list,
            "withdraw": self._withdraw,
        }
        try:
            return await actions[self.args.command](desk)
        finally:
            await desk.adapter.aclose()

    async def _release(self, desk: ReleaseDesk) -> int:
        self.console.require_person()
        look = await desk.look(self.args.ticket, self.args.file)
        with view_copy(folder_of(self.pictures.database), look.fetched.picture) as path:
            show(self.console, look_lines(look, path))
            self._wait_for_the_look(path)
            self.console.require_width()
            prompt = "Passphrase to release this one picture for Claude (empty to stop): "
            approver = unlock(self.approvers, self.args.approver, prompt)
        same_settings(self.args.config, self.config)
        return self._report(desk, desk.release(look, approver.approver_id))

    def _wait_for_the_look(self, path: Path) -> None:
        """``y`` counts only after ``o``: then it was opened, or the person knows that no program
        did."""
        question = "o: open the picture, anything else: stop: "
        answers = ["o"]
        while (said := self.console.ask(question).strip().lower()) in answers:
            if said == "y":
                return
            self._open(path)
            question = "y: I have looked at all of it, o: open it again, anything else: stop: "
            answers = ["o", "y"]
        raise ReplyRefused("not_released")

    def _open(self, path: Path) -> None:
        try:
            self.opener(path)
        except OSError:
            self.console.write("No program opened it. Open the file above yourself.")

    async def _test_release(self, desk: ReleaseDesk) -> int:
        if not self.pictures.scripted_release:
            raise ReplyRefused("scripted_release_off")
        look = await desk.look(self.args.ticket, self.args.file)
        if look.basis is None:
            raise ReplyRefused("not_a_test_target")
        return self._report(desk, desk.release(look, SCRIPTED_ID))

    async def _list(self, desk: ReleaseDesk) -> int:
        found = [_summary(r, desk) for r in desk.releases(self.args.ticket)]
        self.console.write(json.dumps(found, indent=2))
        return 0

    async def _withdraw(self, desk: ReleaseDesk) -> int:
        return self._report(desk, desk.withdraw(self.args.release_id))

    def _report(self, desk: ReleaseDesk, release: Release) -> int:
        self.console.write(json.dumps(_summary(release, desk), indent=2))
        return 0


def _summary(release: Release, desk: ReleaseDesk) -> dict[str, Any]:
    return {
        "release_id": release.release_id,
        "ticket_id": release.ticket_id,
        "file_id": release.file_id,
        "sha256": release.sha256,
        "state": release.state(desk.now()),
        "released_by": release.approver_id,
        "expires_at": release.expires_at,
    }


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise UsageError(message)


def _parser() -> _Parser:
    parser = _Parser(prog="saf-cli picture", description=(__doc__ or "").split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    needed: dict[str, Any] = {"required": True}
    ticket, file = ("--ticket", needed), ("--file", needed | {"help": "file_id, not the name"})
    approver = ("--approver", needed | {"help": "opaque staff id"})
    known: dict[str, tuple[str, list[tuple[str, dict[str, Any]]]]] = {
        "register": (
            "add an approver, also for customer replies (interactive)",
            [approver, ("--by", {"help": "existing approver who vouches (from the second on)"})],
        ),
        "release": (
            "look at one picture and release it for Claude (interactive)",
            [ticket, file, approver],
        ),
        "test-release": ("scripted release for test targets only", [ticket, file]),
        "list": ("show releases, never a name or a picture", [("--ticket", {})]),
        "withdraw": ("end a release at once", [("--release-id", needed)]),
    }
    for name, (text, options) in known.items():
        command = commands.add_parser(name, help=text)
        command.add_argument("--config", type=Path, help="saf.yaml (default: SAF_CONFIG)")
        for flag, settings in options:
            command.add_argument(flag, **settings)
    return parser


def main(
    argv: Sequence[str], console: Console | None = None, opener: Opener = open_in_viewer
) -> int:
    """``argv`` starts with ``picture`` (handed over by ``saf-cli``)."""
    try:
        args = _parser().parse_args(argv[1:])
        return _Commands(load_config(args.config), args, console or Console(), opener).run()
    except SystemExit as exc:  # --help
        return int(exc.code or 0)
    except ReplyRefused as exc:
        return _failed(1, refused=list(exc.reasons))
    except (AdapterRegistryError, UsageError) as exc:  # names of settings and plugins only
        return _failed(2, error=str(exc))
    except AdapterError as exc:  # its message may hold ticket text: the class name only
        return _failed(2, error=type(exc).__name__)
    except (EOFError, KeyboardInterrupt, sqlite3.Error) as exc:
        return _stopped(exc)


def _stopped(exc: BaseException) -> int:
    if isinstance(exc, sqlite3.Error):
        return _failed(2, error="a database is locked or cannot be read; try again")
    return _failed(1, refused=["stopped_without_an_answer"])  # Ctrl-Z or Ctrl-C


def _failed(code: int, **why: Any) -> int:
    print(json.dumps({"ok": False, **why}), file=sys.stderr)
    return code
