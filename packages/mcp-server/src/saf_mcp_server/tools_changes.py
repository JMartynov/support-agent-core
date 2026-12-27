"""Ticket changes that a person may approve (issue #102): store a proposal, and show its state.

Nothing here can approve or apply, and this package never imports ``saf_core.changes.applier``. No
new tool: ``write_note`` (kind ``second_level``) proposes, the part ``changes`` shows the state.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence

from saf_adapter_sdk import AdapterError, MetadataChangeAdapter, MetadataPatch, MetadataPlan
from saf_core.changes import (
    ChangeDesk,
    ChangeDraft,
    ChangeRecords,
    ChangesConfig,
    ChangeStore,
)
from saf_core.gateway.gateway import GatewayError
from saf_core.replies.models import ReplyRefused

from .models import ChangeItem, ChangeStatus
from .service import McpBackend, TicketView, tool_error

log = logging.getLogger(__name__)
#: Stands for the engineer of ``mcp.staff_ref``.
ME = "me"
STATUS_STEP = (
    "PREPARED: waits for a person. APPLIED: done. UNKNOWN or AMBIGUOUS: the engineer runs "
    "saf-cli change check. Any other state: nothing was changed by it."
)
STORED_STEP = (
    "The plan is noted and the proposal {id} waits. Nothing is changed yet and you cannot approve "
    "it. Tell the engineer to run in their own terminal: saf-cli change approve --change-id {id} "
    "--approver <their id>. A new message or note on the ticket ends the proposal."
)
NOT_STORED_STEP = "The plan is noted, but it cannot be approved as a change: {reasons}."
LEFT_OUT = " Not in the proposal, the engineer changes it by hand: {fields}."


def enable(backend: McpBackend, config: ChangesConfig) -> None:
    """Attach the desk when the configuration turns ticket changes on."""
    if not config.enabled:
        return
    store = ChangeStore(config.database, config.retention_days)
    audit = backend.answer_audit()
    records = ChangeRecords(store, audit, backend.auth.tenant_id, backend.now)
    backend.changes = ChangeDesk(records, config)


def _item(draft: ChangeDraft) -> ChangeItem:
    return ChangeItem(
        change_id=draft.change_id,
        state=str(draft.state),
        reason=draft.reason,
        fields=draft.fields,
        expires_at=draft.expires_at,
    )


async def status(backend: McpBackend, view: TicketView) -> ChangeStatus:
    """``view`` proves that the ticket passed the tenant and ACL check."""
    if backend.changes is None:
        raise tool_error("TICKET_CHANGES_OFF")
    drafts = backend.changes.records.drafts(view.bundle.ticket_id)
    return ChangeStatus(changes=[_item(d) for d in drafts], next_step=STATUS_STEP)


async def propose(
    backend: McpBackend, ticket_id: str, patch: MetadataPatch, warnings: Sequence[str]
) -> str:
    """Store what the configuration allows of the patch. Returns the next step for the client."""
    desk = backend.changes
    assert desk is not None
    wanted = patch.model_dump(exclude_none=True)
    left_out = sorted(wanted.keys() - set(desk.config.fields))
    try:
        plan = await _plan(backend, ticket_id, wanted.keys() - set(left_out), patch)
        draft = desk.propose(ticket_id, plan.version_token, plan.changes, warnings)
    except ReplyRefused as exc:
        step = NOT_STORED_STEP.format(reasons=", ".join(exc.reasons))
    except sqlite3.Error as exc:  # the note is written: an error here would invite a second one
        log.error("a ticket change could not be stored: %s", type(exc).__name__)
        step = NOT_STORED_STEP.format(reasons="it could not be stored; do not write the note again")
    except (AdapterError, GatewayError) as exc:  # its message may hold ticket text
        log.warning("a ticket change could not be planned: %s", type(exc).__name__)
        step = NOT_STORED_STEP.format(reasons="the helpdesk did not answer, try again later")
    else:
        step = STORED_STEP.format(id=draft.change_id)
    return step + (LEFT_OUT.format(fields=", ".join(left_out)) if left_out else "")


def _changing_adapter(backend: McpBackend, fields: set[str]) -> MetadataChangeAdapter:
    adapter, switch = backend.adapter, backend.kill_switch
    if switch is None or not switch.are_ticket_changes_enabled(backend.auth.tenant_id):
        raise ReplyRefused("ticket_changes_off")
    if not fields:
        raise ReplyRefused("no_field_is_switched_on")
    if not isinstance(adapter, MetadataChangeAdapter):
        raise ReplyRefused("adapter_has_no_ticket_changes")
    return adapter


async def _plan(
    backend: McpBackend, ticket_id: str, fields: set[str], patch: MetadataPatch
) -> MetadataPlan:
    adapter = _changing_adapter(backend, fields)
    allowed = MetadataPatch.model_validate(patch.model_dump(include=fields))
    plan = await backend.guarded(lambda: adapter.plan_metadata_change(ticket_id, allowed))
    if plan.refused:
        raise ReplyRefused(*plan.refused)
    if not plan.changes:
        raise ReplyRefused("nothing_to_change")
    return plan
