"""From the question to the sent reply without a model (core #117): the calls that Claude would make
on one side, the approver's command on the other.

The sides share only the files of the installation, as in real use: the MCP server is built from
``saf.yaml``, and ``saf-cli reply`` opens its own connection. The person at the screen is played by
a console with prepared answers, so the ordinary approval is used and not the scripted approver. The
connector's repository brings the simulator and the tickets.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import json
import re
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.types import CallToolResult, ImageContent, TextContent
from saf_core.config import load_config
from saf_core.picture_release import cli as picture_cli
from saf_core.replies import cli
from saf_core.replies.screen import MIN_COLUMNS
from saf_mcp_server.auth import load_mcp_section
from saf_mcp_server.server import build_backend, build_server

from . import steps

APPROVER = "staff_1"
Command = Callable[[Sequence[str], cli.Console], int]
_MARKS = re.compile(r"</?untrusted_[a-z_]+>")
PASSPHRASE = "FAKE passphrase of a person"  # noqa: S105 - test value


def _texts(result: CallToolResult) -> list[str]:
    return [block.text for block in result.content if isinstance(block, TextContent)]


def _told(result: CallToolResult) -> dict[str, Any]:
    """The answer of a tool without an output schema: its first text."""
    return steps.as_object(next(iter(_texts(result)), ""))


@dataclass(frozen=True)
class _Person:
    passphrase: str = PASSPHRASE
    terminal: bool = True
    says: tuple[str, ...] = ()


@dataclass
class Answered:
    """What a command showed to the person at the terminal, and how it ended."""

    code: int
    screen: list[str] = field(default_factory=list)
    refused: str = ""
    #: The pictures that the person's viewer was given.
    looked: list[bytes] = field(default_factory=list)

    def shown(self, name: str) -> str:
        """The value on the screen's lines with this name, for example ``To``."""
        rows = [line.split(" | ", 1) for line in self.screen if " | " in line]
        return "".join(value for label, value in rows if label.rsplit(None, 1)[0] == name)


@dataclass(frozen=True)
class ReplyFlow:
    config: Path
    client: Client

    @classmethod
    @contextlib.asynccontextmanager
    async def started(cls, config: Path) -> AsyncIterator[ReplyFlow]:
        """One chat: the server remembers what it has shown."""
        settings = load_config(config)
        backend = build_backend(settings, load_mcp_section(settings))
        try:
            async with Client(build_server(backend)) as client:
                yield cls(config, client)
        finally:
            await backend.adapter.aclose()

    # ------------------------------------------------------------------ Claude's side
    async def tools(self) -> set[str]:
        return {tool.name for tool in (await self.client.list_tools()).tools}

    async def ask(self, step: str, **given: Any) -> dict[str, Any]:
        result = await self.client.call_tool(*steps.request(step, given))
        if result.is_error:
            raise AssertionError(f"{step} failed: {result.content}")
        return steps.answer(step, result.structured_content or _told(result))

    async def found(self, **search: Any) -> dict[str, dict[str, Any]]:
        """Ticket id -> its line: the list, and the ticket whose id or number was the text."""
        page = await self.ask(steps.FOUND, **search)
        rows = [*page["tickets"], *filter(None, [page["ticket_with_this_id"]])]
        return {ticket["ticket_id"]: ticket for ticket in rows}

    async def prepare(self, ticket: dict[str, Any], text: str, **given: Any) -> dict[str, Any]:
        """``ticket``: what ``read_ticket:messages`` returned for the opened ticket."""
        names = ("ticket_id", "correlation_id")
        return await self.ask(steps.REPLY, **{n: ticket[n] for n in names}, text=text, **given)

    async def status(self, ticket_id: str) -> list[tuple[str, str | None]]:
        """State and reason of every reply to the ticket, as Claude can report them."""
        told = await self.ask(steps.REPLIES, ticket_id=ticket_id)
        return [(reply["state"], reply["reason"]) for reply in told["replies"]]

    # ------------------------------------------------------------------ the person's side
    async def command(
        self, name: str, *args: str, passphrase: str = PASSPHRASE, terminal: bool = True
    ) -> Answered:
        """``saf-cli reply <name>``. ``terminal=False``: as from a program without a window."""
        return await self._run(cli.main, ["reply", name, *args], _Person(passphrase, terminal))

    async def _run(self, main: Command, asked: list[str], person: _Person) -> Answered:
        done, errors = Answered(0), io.StringIO()
        says = iter(person.says)
        console = cli.Console(
            interactive=lambda: person.terminal,
            passphrase=lambda _: person.passphrase,
            write=lambda text: done.screen.extend(text.split("\n")),
            ask=lambda _: next(says, ""),
            columns=lambda: MIN_COLUMNS,
        )
        argv = [*asked, "--config", str(self.config)]
        with contextlib.redirect_stderr(errors):
            done.code = await asyncio.to_thread(main, argv, console)
        answers = [line for line in errors.getvalue().splitlines() if line.startswith("{")]
        done.refused = " ".join(
            " ".join(told.get("refused") or [str(told.get("error"))])
            for told in map(json.loads, answers)
        )
        return done

    async def release_picture(self, ticket_id: str, file_id: str) -> Answered:
        """The person opens the picture, looks at it and types the passphrase."""
        what = ["--ticket", ticket_id, "--file", file_id, "--approver", APPROVER]
        looked: list[bytes] = []

        def main(argv: Sequence[str], console: cli.Console) -> int:
            return picture_cli.main(argv, console, lambda path: looked.append(path.read_bytes()))

        person = _Person(says=("o", "y"))
        done = await self._run(main, ["picture", "release", *what], person)
        done.looked = looked
        return done

    async def files(self, ticket_id: str) -> dict[str, str]:
        """Name -> ``file_id`` of the ticket's files."""
        listed = await self.ask(steps.FILES, ticket_id=ticket_id)
        return {_MARKS.sub("", f["filename"]).strip(): f["file_id"] for f in listed["files"]}

    async def open_file(self, ticket_id: str, file_id: str) -> tuple[str, list[bytes]]:
        """The text that Claude gets, also of a refusal, and the pictures."""
        given = {"ticket_id": ticket_id, "file_id": file_id}
        result = await self.client.call_tool(steps.FILE, given)
        images = [base64.b64decode(b.data) for b in result.content if isinstance(b, ImageContent)]
        return "\n".join(_texts(result)), images

    async def register(self) -> Answered:
        return await self.command("register", "--approver", APPROVER)

    async def approve(self, reply_id: str, **given: Any) -> Answered:
        """The person reads the screen and types the passphrase."""
        return await self.command(
            "approve", "--reply-id", reply_id, "--approver", APPROVER, **given
        )
