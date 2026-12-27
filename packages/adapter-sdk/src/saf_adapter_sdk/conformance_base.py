"""Helpers shared by the Conformance Suite modules."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, Literal

from .email_address import EMAIL
from .protocol import TicketSystemAdapter

if TYPE_CHECKING:
    from .conformance import ConformanceTarget

Status = Literal["passed", "failed", "skipped"]
EMAIL_RE = EMAIL


class CheckFailed(AssertionError):  # noqa: N818 - reported as a result, never raised to callers
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


async def with_adapter(
    target: ConformanceTarget,
    fn: Callable[[TicketSystemAdapter], Awaitable[None]],
    config: Mapping[str, Any] | None = None,
) -> None:
    adapter = target.factory(target.config if config is None else config)
    try:
        await fn(adapter)
    finally:
        await adapter.aclose()
