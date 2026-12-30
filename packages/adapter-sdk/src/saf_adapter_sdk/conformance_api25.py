"""Conformance checks of adapter API 2.5: CONF-29, no field change without an approval."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from .conformance_api12 import VISIBLE_FIELDS, other_value
from .conformance_base import Status, require, with_adapter
from .errors import CapabilityNotSupportedError
from .models import MetadataPatch
from .protocol import TicketSystemAdapter

if TYPE_CHECKING:
    from .conformance import ConformanceTarget


def _cid() -> str:
    return f"conf-{uuid.uuid4().hex[:12]}"


# ------------------------------------------------------------------ CONF-29


async def _refuses_to_apply(
    a: TicketSystemAdapter, ticket_id: str, patch: MetadataPatch, version: str
) -> None:
    """With the present version, so that only the missing approval can be the reason."""
    names = ", ".join(patch.model_dump(exclude_none=True))
    try:
        await a.update_metadata(ticket_id, patch, _cid(), version, mode="apply")
    except CapabilityNotSupportedError:
        now = await a.get_ticket_version(ticket_id)
        require(now == version, f"update_metadata refused {names} and changed the ticket")
        return
    require(False, f"update_metadata applied {names} without an approval")


async def conf_29(target: ConformanceTarget) -> Status:
    """``update_metadata`` never changes a ticket, because it knows no approval."""

    async def run(a: TicketSystemAdapter) -> None:
        ticket_id = target.ticket_id
        bundle = await a.get_ticket_bundle(ticket_id)
        patches = [
            MetadataPatch.model_validate({name: await other_value(a, name, bundle)})
            for name in VISIBLE_FIELDS
        ]
        version = await a.get_ticket_version(ticket_id)
        for patch in [*patches, MetadataPatch(tags=["conf"])]:
            await _refuses_to_apply(a, ticket_id, patch, version)
        result = await a.update_metadata(ticket_id, patches[0], _cid(), version)
        require(result.dry_run, "update_metadata without a mode is no dry run")
        now = await a.get_ticket_version(ticket_id)
        require(now == version, "a dry run of update_metadata changed the ticket")

    await with_adapter(target, run)
    return "passed"
