"""Is a ticket really gone (issue #97)? One "not found" may be a fault of the helpdesk."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from saf_adapter_sdk import NotFoundError

T = TypeVar("T")
#: The reason on everything that ends with the ticket.
TICKET_UNAVAILABLE = "ticket_unavailable"
CONFIRM_AFTER_SEC = 2.0


async def read_or_gone(read: Callable[[], Awaitable[T]], pause_sec: float = CONFIRM_AFTER_SEC) -> T:
    """``NotFoundError`` only if a second read, after a pause, does not find the ticket either.
    Any other error, a network fault for example, is raised as it is and proves nothing."""
    try:
        return await read()
    except NotFoundError:
        await asyncio.sleep(pause_sec)
    return await read()
