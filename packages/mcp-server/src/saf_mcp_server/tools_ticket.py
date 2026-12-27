"""``read_ticket``: everything about one ticket in one call, from one read of the helpdesk.

Each part is a result of its own with its own size limit (``tools_read.checked``) and its own
checks; there is no limit for all parts together, because the usual parts are few. A part that
fails does not take the others with it: it is named in ``not_available``.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from . import attachments, chat, tools_changes, tools_customer, tools_read, tools_reply
from .chat_changes import TicketHash, as_shown, is_shown, token_key
from .models import Out, TicketRead
from .service import ASK_PERSON, NOW_WRITING, ChatStep, McpBackend, TicketView, tool_error

log = logging.getLogger(__name__)
TOOL_NAME = "read_ticket"
USUAL_PARTS = ("messages", "times", "customer")


@dataclass(frozen=True)
class Asked:
    parts: Sequence[str] | None = None
    since: str | None = None
    page: int | None = None
    #: The text of the part ``guide``: the chat guide or, without the chat, the company rules.
    guide: str | None = None
    #: The engineer has asked to work on this ticket (issue #164).
    open_for_writing: bool = False

    def names(self, extras: Sequence[str]) -> list[str]:
        """``since`` and ``page`` belong to one part each, so they ask for it too, if it exists."""
        names = list(self.parts) if self.parts is not None else [*USUAL_PARTS, *extras]
        names += ["stage"] if self.since is not None and "stage" in extras else []
        names += ["history"] if self.page is not None else []
        return list(dict.fromkeys(names))

    def starts_chat(self) -> bool:
        """Issue #164: the guide, the stage by name, or a refresh opens the first ticket. They never
        move the chat to another one: Claude also reads them of a possible duplicate."""
        return self.since is not None or bool({"guide", "stage"} & set(self.parts or ()))


Part = Callable[[McpBackend, TicketView, Asked], Awaitable[Out | str | None]]


async def _messages(backend: McpBackend, view: TicketView, _: Asked) -> Out:
    return await tools_read.investigation_bundle(backend, view)


async def _times(backend: McpBackend, view: TicketView, _: Asked) -> Out:
    return tools_read.checked(await tools_read.sla_and_rules(backend, view))


async def _customer(backend: McpBackend, view: TicketView, _: Asked) -> Out:
    return tools_read.checked(await tools_read.episodic_context(backend, view))


async def _files(backend: McpBackend, view: TicketView, _: Asked) -> Out:
    return tools_read.checked(await attachments.list_files(backend, view))


async def _replies(backend: McpBackend, view: TicketView, _: Asked) -> Out:
    return tools_read.checked(await tools_reply.status(backend, view))


async def _changes(backend: McpBackend, view: TicketView, _: Asked) -> Out:
    return tools_read.checked(await tools_changes.status(backend, view))


async def _history(backend: McpBackend, view: TicketView, asked: Asked) -> Out:
    return await tools_read.full_history(backend, view, asked.page or 1)


async def _stage(backend: McpBackend, view: TicketView, asked: Asked) -> Out:
    return tools_read.checked(await chat.stage_of(backend, view, asked.since))


async def _values(backend: McpBackend, view: TicketView, _: Asked) -> Out:
    return await tools_read.allowed_values(backend, view)


async def _other_tickets(backend: McpBackend, view: TicketView, _: Asked) -> Out:
    return await tools_customer.customer_tickets(backend, view)


async def _guide(_: McpBackend, __: TicketView, asked: Asked) -> str | None:
    return asked.guide


PARTS: Mapping[str, Part] = {
    "messages": _messages,
    "times": _times,
    "customer": _customer,
    "files": _files,
    "replies": _replies,
    "changes": _changes,
    "history": _history,
    "stage": _stage,
    "values": _values,
    tools_customer.PART: _other_tickets,
    "guide": _guide,
}


def offered_parts(backend: McpBackend) -> tuple[str, ...]:
    """What this installation has switched on."""
    off = {
        "files": backend.attachments is None,
        "replies": backend.replies is None,
        "changes": backend.changes is None,
        "stage": backend.chat_stages is None,
        "guide": not backend.usual_extras,
    }
    return tuple(name for name in PARTS if not off.get(name, False))


async def _answer(
    name: str, backend: McpBackend, view: TicketView, asked: Asked
) -> Out | str | ToolError | None:
    try:
        return await PARTS[name](backend, view, asked)
    except ToolError as exc:
        return exc
    except Exception as exc:  # noqa: BLE001 - any defect: code and next step, no details
        log.error("part %s of a ticket failed unexpectedly: %s", name, type(exc).__name__)
        return tool_error("INTERNAL_ERROR", ASK_PERSON)


def _newest_seen(found: Mapping[str, Any], asked: Asked, mac: Callable[[], TicketHash]) -> bool:
    """Whether the caller knows the ticket as it is now. Without this, an id from a part such as
    ``files`` would let a reply pass that ignores the customer's latest message. "Nothing changed"
    is enough only since a call that showed the messages: its token says so."""
    if "messages" in found or ("history" in found and (asked.page or 1) == 1):
        return True
    stage = found.get("stage")
    unchanged = stage is not None and stage.changed is False
    return unchanged and asked.since is not None and is_shown(mac(), asked.since)


def _chat_step(backend: McpBackend, asked: Asked) -> ChatStep | None:
    if backend.chat_stages is None:
        return None
    if asked.open_for_writing:
        return "move"
    return "start" if asked.starts_chat() else None


def _writing(backend: McpBackend, view: TicketView, step: ChatStep | None) -> str | None:
    """What the engineer has to know about the open ticket after this read."""
    bundle = view.bundle
    moved = step == "move" and backend.open_chat_ticket == bundle.ticket_id
    if moved and backend.write_only_to_open_ticket:
        return NOW_WRITING.format(ticket=bundle.number or bundle.ticket_id)
    return backend.not_confirmed(view.bundle)


async def read_ticket(backend: McpBackend, ticket_id: str, asked: Asked) -> TicketRead:
    names = asked.names(backend.usual_extras)
    if not names:
        raise tool_error("NO_PARTS", "name at least one part, or leave parts out")
    step = _chat_step(backend, asked)
    view = await backend.open_ticket(ticket_id, step)
    answers = {name: await _answer(name, backend, view, asked) for name in names}
    failed = {name: answer for name, answer in answers.items() if isinstance(answer, ToolError)}
    found: dict[str, Any] = {name: answers[name] for name in names if name not in failed}
    if not found:
        raise failed[names[0]]

    def mac() -> TicketHash:
        return TicketHash(token_key(backend.db), view.bundle.ticket_id)

    seen = _newest_seen(found, asked, mac)
    if seen and "stage" in found:
        token = as_shown(mac(), found["stage"].since_token)
        found["stage"] = found["stage"].model_copy(update={"since_token": token})
    return TicketRead(
        ticket_id=view.bundle.ticket_id,
        correlation_id=view.correlation_id if seen else None,
        prompt_injection_suspected=view.prompt_injection,
        writing=_writing(backend, view, step),
        not_available={name: str(exc) for name, exc in failed.items()},
        **found,
    )
