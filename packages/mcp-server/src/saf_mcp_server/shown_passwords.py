"""Passwords that the model has seen in an attached file (H-13).

By the owner's decision files are shown to the model as they are. A password from a file is replaced
in every note, and a customer reply that contains one is refused. Work on a ticket is never stopped
by it, and other tickets are not affected.
"""

from __future__ import annotations

import functools
import html
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any

from saf_core.attachments.hiding import visible

from .models import WriteOutcome

if TYPE_CHECKING:
    from .service import McpBackend

MARK = "[REDACTED:SECRET]"
IN_REPLY = "PASSWORD_FROM_FILE"
_TICKETS = 200
_PER_TICKET = 500
#: Arguments that are no text of the model.
_NO_TEXT = frozenset({"ticket_id", "correlation_id", "expected_version", "kind"})
Tool = Callable[..., Awaitable[Any]]


class ShownPasswords:
    """Kept in memory, per ticket, until the server stops. Never stored or logged."""

    def __init__(self) -> None:
        self._tickets: dict[str, dict[str, None]] = {}

    def remember(self, ticket_id: str, values: Iterable[str]) -> None:
        new = [_plain(value) for value in values]
        if not new:
            return
        kept = self._tickets.pop(ticket_id, {})
        for value in new:
            kept.pop(value, None)
            kept[value] = None
        self._tickets[ticket_id] = _newest(kept, _PER_TICKET)
        self._tickets = _newest(self._tickets, _TICKETS)

    def replaced(self, ticket_id: str, arguments: Mapping[str, Any]) -> tuple[dict[str, Any], int]:
        """The arguments of a tool call without passwords, and how many places were replaced."""
        values = self._tickets.get(ticket_id)
        if not values:
            return dict(arguments), 0
        counted = _Replacing(values)
        cleaned = {
            name: value if name in _NO_TEXT else counted.clean(value)
            for name, value in arguments.items()
        }
        return cleaned, counted.places


def _newest(items: dict[str, Any], limit: int) -> dict[str, Any]:
    return dict(list(items.items())[-limit:])


def _plain(text: str) -> str:
    """Without disguise: character references and hidden characters."""
    return visible(html.unescape(text))


def _is_word(text: str, start: int, end: int) -> bool:
    """Not a part of a longer word."""
    return not (text[start - 1 : start].isalnum() or text[end : end + 1].isalnum())


def _without(value: str, text: str) -> tuple[str, int]:
    """Plain search, no pattern built from a file: its time cannot explode."""
    parts: list[str] = []
    done = 0
    start = text.find(value)
    while start >= 0:
        end = start + len(value)
        if _is_word(text, start, end):
            parts += [text[done:start], MARK]
            done = end
        start = text.find(value, end)
    return "".join([*parts, text[done:]]), len(parts) // 2


class _Replacing:
    def __init__(self, values: Iterable[str]) -> None:
        self._longest_first = sorted(values, key=len, reverse=True)
        self.places = 0

    def clean(self, value: Any) -> Any:
        if isinstance(value, str):
            return "\n".join(map(self._line, value.split("\n")))
        if isinstance(value, Mapping):
            return {key: self.clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.clean(item) for item in value]
        return value

    def _line(self, line: str) -> str:
        """A line without a password stays exactly as it was."""
        # Undoing a disguise makes a line shorter, never longer.
        if len(line) < len(self._longest_first[-1]):
            return line
        cleaned, before = _plain(line), self.places
        for value in self._longest_first:
            cleaned, places = _without(value, cleaned)
            self.places += places
        return cleaned if self.places > before else line


def _told(outcome: WriteOutcome, places: int) -> WriteOutcome:
    where = "1 place" if places == 1 else f"{places} places"
    text = f"A password from an attached file was replaced by {MARK} in {where}. Tell the engineer."
    return outcome.model_copy(update={"next_step": f"{outcome.next_step} {text}".strip()})


def replace_in_notes(backend: McpBackend, tool: Tool) -> Tool:
    """For a tool that writes for staff: the text is cleaned and then handled as usual."""

    @functools.wraps(tool)
    async def call(**arguments: Any) -> Any:
        if backend.attachments is None:
            return await tool(**arguments)
        seen = backend.attachments.shown_passwords
        cleaned, places = seen.replaced(arguments["ticket_id"], arguments)
        outcome = await tool(**cleaned)
        return _told(outcome, places) if places else outcome

    return call


def refuse_in_replies(backend: McpBackend, tool: Tool) -> Tool:
    """For a text that a customer would get. Names the field, never the value."""

    @functools.wraps(tool)
    async def call(**arguments: Any) -> Any:
        if backend.attachments is not None:
            seen = backend.attachments.shown_passwords
            cleaned, _ = seen.replaced(arguments["ticket_id"], arguments)
            fields = sorted(name for name in arguments if cleaned[name] != arguments[name])
            if fields:
                raise _refused(fields)
        return await tool(**arguments)

    return call


def _refused(fields: list[str]) -> Exception:
    from .service import tool_error

    where = ", ".join(fields)
    return tool_error(IN_REPLY, f"{where} contains a password from an attached file; leave it out")
