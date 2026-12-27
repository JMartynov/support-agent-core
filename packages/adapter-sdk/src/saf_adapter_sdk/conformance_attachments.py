"""Conformance check of the optional attachment download (H-13): CONF-21."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .conformance_base import Status, require, with_adapter
from .errors import CapabilityNotSupportedError, NotFoundError
from .protocol import TicketSystemAdapter

if TYPE_CHECKING:
    from .conformance import ConformanceTarget

MISSING = "conf_missing_attachment"


async def _content(adapter: TicketSystemAdapter, attachment_id: str) -> bytes | None:
    """``None``: the adapter does not download attachments."""
    try:
        stream = await adapter.download_attachment_stream(attachment_id)
    except CapabilityNotSupportedError:
        return None
    return None if stream is None else b"".join([chunk async for chunk in stream])


async def _downloads(adapter: TicketSystemAdapter) -> bool:
    try:
        content = await _content(adapter, MISSING)
    except NotFoundError:
        return True
    require(content is None, "a missing attachment was delivered instead of NotFoundError")
    return False


async def conf_21(target: ConformanceTarget) -> Status:
    """A missing file is ``NotFoundError``; an existing one arrives complete and in order."""
    status: Status = "passed"

    async def run(adapter: TicketSystemAdapter) -> None:
        nonlocal status
        if not await _downloads(adapter):
            require(target.attachment is None, "the named attachment cannot be downloaded")
        elif target.attachment is None:
            status = "skipped"
        else:
            attachment_id, expected = target.attachment
            content = await _content(adapter, attachment_id)
            require(content == expected, "the attachment arrived changed or incomplete")

    await with_adapter(target, run)
    return status
