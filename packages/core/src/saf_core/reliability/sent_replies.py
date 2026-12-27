"""Customer replies in the execution ledger: their step, and which messages are such replies.

Used by the sender (``replies.sender``) and by the echo check of an unattended run (issue #86),
which must recognise a reply that this installation sent. Only ids are compared, never texts: a
colleague may send the same words. Only a step that is SUCCEEDED counts.
"""

from __future__ import annotations

import json
from collections.abc import Mapping

from saf_adapter_sdk import CanonicalTicketBundle

from .ledger import ExecutionLedger, KeyParts, LedgerStatus, StepKey, idempotency_key

WORKFLOW_VERSION = "saf-customer-reply-v1"
ACTION_TYPE = "customer_reply"


def reply_step_key(tenant_id: str, ticket_id: str, reply_id: str) -> StepKey:
    parts = KeyParts(tenant_id, ticket_id, reply_id, WORKFLOW_VERSION, ACTION_TYPE)
    return StepKey(tenant_id, idempotency_key(parts), 0)


def with_own_replies_marked(
    ledger: ExecutionLedger, tenant_id: str, bundle: CanonicalTicketBundle
) -> CanonicalTicketBundle:
    """The whole ticket with our own replies as actions of the agent: then they are no new
    message to answer. ``bundle`` itself if there are none, or if no other message is left."""
    whole = bundle.untrimmed or bundle
    refs = {e.message_ref: e.entry_id for e in whole.entries if e.message_ref and e.kind == "staff"}
    ours = _sent(ledger, tenant_id, bundle.ticket_id, refs)
    if not ours:
        return bundle
    entries = [
        e.model_copy(update={"is_agent_action": True}) if e.entry_id in ours else e
        for e in whole.entries
    ]
    if not any(e.kind in ("client", "staff") and not e.is_agent_action for e in entries):
        return bundle
    return whole.model_copy(update={"entries": entries})


def _sent(
    ledger: ExecutionLedger, tenant_id: str, ticket_id: str, refs: Mapping[str, str]
) -> set[str]:
    """The entry ids of the confirmed replies. The key proves that a step is a reply on this
    ticket: a note or a message of another ticket could have the same reference."""
    if not refs:
        return set()
    conn = ledger.connect()
    try:
        rows = conn.execute(
            "SELECT idempotency_key, correlation_id, external_result_ref FROM execution_ledger "
            "WHERE tenant_id = ? AND status = ? "
            "AND external_result_ref IN (SELECT value FROM json_each(?))",
            (tenant_id, str(LedgerStatus.SUCCEEDED), json.dumps(sorted(refs))),
        ).fetchall()
    finally:
        conn.close()
    return {
        refs[row["external_result_ref"]]
        for row in rows
        if reply_step_key(tenant_id, ticket_id, row["correlation_id"]).idempotency_key
        == row["idempotency_key"]
    }
