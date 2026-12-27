"""Customer replies (H-07, ADR-013): prepare, and show status.

Nothing here can approve or send, and this package never imports ``saf_core.replies.sender``. A
ticket that must go to a person gets the existing warning note instead of a prepared reply.
"""

from __future__ import annotations

import logging
import sqlite3

from saf_adapter_sdk import AdapterError, ReplyNotPossibleError, unstorable_in
from saf_core.gateway.gateway import GatewayError
from saf_core.knowledge.engine import KnowledgeEngine
from saf_core.models import DraftReplyProposal
from saf_core.policy.engine import TICKET_UNREADABLE
from saf_core.replies import (
    Draft,
    RepliesConfig,
    ReplyDesk,
    ReplyGate,
    ReplyProposal,
    ReplyRecords,
    ReplyRefused,
    ReplyRules,
    ReplyStore,
)
from saf_core.replies.characters import named

from . import other_tickets
from .models import ReplyItem, ReplyOutcome, ReplyStatus
from .service import McpBackend, TicketView, tool_error
from .ticket_stops import known_stops, other_ticket_problem
from .tools_handover import queue_call, queue_for_human
from .tools_write import WriteCall

log = logging.getLogger(__name__)
PREPARED_STEP = (
    "Nothing was sent. Tell the engineer the ticket's number and subject, and that a person must "
    "approve the reply in their own terminal: saf-cli reply approve --reply-id {reply_id} "
    "--approver <staff id> --config <saf.yaml>. You cannot approve or send it: do not run this "
    "command."
)
MARKED_STEP = (
    " The reasons name doubtful wording. The engineer decides about each such passage when "
    "approving; you cannot confirm it. Tell the engineer."
)
REJECTED_STEP = "Nothing was stored. Correct the text for the listed reasons and prepare it again."
_OUR_NAMES = (
    " Leave out names and ids of our own programs and logs. Say in plain words what was checked."
)
#: How to reword, for the model. It must not explain what the rule looks for.
REWORD = {
    "asks_for_credentials": (
        " Never ask for login data. If you need to know how the customer signs in, ask that as the "
        "last sentence, and offer a method other than a password."
    ),
    "advises_data_deletion": (
        " Do not tell the customer to delete data. Ask what they want to reach, or use the whole "
        "sentence of a cited public article that gives this step. Else leave it to the engineer."
    ),
    "absolute_safety": (
        " Do not calm the customer about the step. Say what it changes and what to do before it, "
        "for example a backup."
    ),
    "internal_statement": (
        " Leave out our notes, our instructions and every opinion about the customer. Say only "
        "what helps them."
    ),
    "log_id": _OUR_NAMES,
    "tool_name": _OUR_NAMES,
    "same_as_sent_reply": (
        " The customer already has this reply. Read the ticket again and answer only what is new. "
        "If nothing is new, prepare no reply."
    ),
}
NOT_KEPT_STEP = (
    " The helpdesk cannot keep {}: write it in another way, for example \u201c \u201d as quotation "
    'marks and "degrees" for the sign, and leave out emoji and invisible characters.'
)
#: Shown before a reply is written, if the helpdesk loses them. A refusal names any other one.
_COMMON_SIGNS = "\u00ab\u00bb\u201c\u201d\u201e\u2013\u2026\u20ac\u00b0\u00a9\u00ae\u2122\u2714"
_EMOJI = "\U0001f600"
ANOTHER_TICKET_STEP = (
    " The text repeats something of another ticket that you saw. Write the reply only from this "
    "ticket and the knowledge articles."
)
INTERNAL_STEP = (
    " The text repeats something of an internal source. Say in plain words what the customer can "
    "do, without names of files, code, commits or issue numbers."
)
NOT_CHECKED_STEP = (
    "This server has shown so many tickets that it can no longer check replies for text of other "
    "tickets. Do not try again: tell the engineer to restart the server and start a new chat."
)
OTHER_TICKET_STEPS = {
    other_tickets.LABEL: REJECTED_STEP + ANOTHER_TICKET_STEP,
    other_tickets.LABEL_INTERNAL: REJECTED_STEP + INTERNAL_STEP,
    other_tickets.LABEL_FULL: NOT_CHECKED_STEP,
}
HANDED_OVER_STEP = (
    "A human must answer this ticket. Do not prepare another reply for it. The note on the ticket "
    "only warns: add your findings with write_note, kind handover, if you have not done so."
)
NOT_CONFIRMED_STEP = (
    "A human must answer this ticket, but the hand-over note is not confirmed to be on it. Tell "
    "the engineer now. Do not prepare another reply for it."
)
STALE_STEP = "The ticket changed. Call read_ticket without parts and use its new correlation_id."
BLOCKED_STEP = "No reply can be prepared here. Tell the engineer to answer in the helpdesk."
STATUS_STEP = (
    "PREPARED: waiting for a person. SENT: accepted by the helpdesk, which does not prove "
    "delivery; delivery unknown: the helpdesk does not report it. DELIVERY_FAILED: not delivered. "
    "CANCELLED: not sent; rejected:... means that a person refused it. EXPIRED: not sent, nobody "
    "approved it in time. NOT_SENT: not sent. SENDING or UNKNOWN: not known yet, the engineer "
    "runs saf-cli reply check. AMBIGUOUS: the engineer looks at the ticket in the helpdesk, then "
    "runs saf-cli reply resolve."
)


def enable(backend: McpBackend, config: RepliesConfig) -> None:
    """Attach the reply desk when the configuration turns customer replies on."""
    if not config.enabled:
        return
    rules = ReplyRules(backend.auth, backend.settings, backend.kill_switch, config)
    gate = ReplyGate(backend.adapter, KnowledgeEngine(backend.db), rules, backend.now)
    store = ReplyStore(config.database, config.retention_days)
    audit = backend.answer_audit()
    tenant = backend.auth.tenant_id
    records = ReplyRecords(store, audit, tenant, backend.now)
    backend.replies = ReplyDesk(gate, records, config)


def _desk(backend: McpBackend) -> ReplyDesk:
    if backend.replies is None:
        raise tool_error("CUSTOMER_REPLIES_OFF")
    return backend.replies


def _item(draft: Draft) -> ReplyItem:
    return ReplyItem(
        reply_id=draft.reply_id,
        state=str(draft.state),
        reason=draft.reason,
        channel=draft.channel,
        delivery=draft.delivery,
        created_at=draft.created_at,
        expires_at=draft.expires_at,
    )


async def _refusal(call: WriteCall, view: TicketView, text: str) -> ReplyOutcome | None:
    """Why the text does not even get to the reply desk."""
    backend, ticket_id = call.backend, call.ticket_id
    if view.unreadable:
        return await _hand_over(backend, ticket_id, [TICKET_UNREADABLE])
    if view.correlation_id != call.correlation_id:
        return _outcome(ticket_id, "STALE_CONTEXT", ["correlation_id_changed"], STALE_STEP)
    # A ticket with a stop reason goes to a person, whatever the text is.
    problem = other_ticket_problem(backend, view, text)
    if problem is not None and not known_stops(backend, view):
        _record_problem(backend, ticket_id, problem)
        return _outcome(ticket_id, "REJECTED", [problem], OTHER_TICKET_STEPS[problem])
    return None


async def prepare(
    call: WriteCall, text: str, cited_kb_ids: list[str], cited_template_ids: list[str]
) -> ReplyOutcome:
    backend, ticket_id = call.backend, call.ticket_id
    desk = _desk(backend)
    view = await backend.open_to_write(ticket_id)
    refusal = await _refusal(call, view, text)
    if refusal is not None:
        return refusal
    await backend.ensure_knowledge()
    proposal = DraftReplyProposal(
        text=text, cited_kb_ids=cited_kb_ids, cited_template_ids=cited_template_ids
    )
    stops = known_stops(backend, view)
    try:
        result = await backend.guarded(lambda: desk.prepare(ticket_id, proposal, stops))
    except ReplyRefused as exc:
        return _outcome(ticket_id, "BLOCKED", list(exc.reasons), BLOCKED_STEP)
    except ReplyNotPossibleError as exc:
        return _outcome(ticket_id, "BLOCKED", [exc.reason], BLOCKED_STEP)
    except (AdapterError, GatewayError) as exc:
        code = getattr(exc, "code", "ADAPTER_ERROR")
        raise tool_error(str(code), type(exc).__name__) from None
    if result.stop_reasons:
        return await _hand_over(backend, ticket_id, result.stop_reasons)
    return _prepared(ticket_id, result)


async def reply_stops(backend: McpBackend, view: TicketView) -> list[str] | None:
    """Why every reply on this ticket would be refused, whatever its text: the checks of ``prepare``
    without a text, so that nobody writes one for nothing. Labels only; nothing is recorded.
    ``None``: customer replies are not configured, or the check got no answer."""
    desk, ticket_id = backend.replies, view.bundle.ticket_id
    if desk is None:
        return None
    if view.unreadable:
        return [TICKET_UNREADABLE]
    try:
        found = await backend.guarded(lambda: desk.stops(ticket_id))
    except ReplyRefused as exc:
        return list(exc.reasons)
    except ReplyNotPossibleError as exc:
        return [exc.reason]
    except (AdapterError, GatewayError, sqlite3.Error) as exc:  # the report is useful without it
        log.warning("reply_stops not checked: %s", type(exc).__name__)
        return None
    return list(dict.fromkeys([*known_stops(backend, view), *found]))


async def characters_to_avoid(backend: McpBackend) -> list[str]:
    """For the ticket's bundle, so that the first draft is written without them."""
    if backend.replies is None:
        return []
    caps = await backend.answered(backend.adapter.get_capabilities)
    lost = unstorable_in(_COMMON_SIGNS + _EMOJI, caps.unstorable_characters)
    return ["emoji" if character == _EMOJI else character for character in lost]


def _hints(result: ReplyProposal) -> str:
    lost = result.lost_characters
    not_kept = NOT_KEPT_STEP.format(named(lost)) if lost else ""
    hints = dict.fromkeys(REWORD.get(problem, "") for problem in result.problems)
    return "".join(hints) + not_kept


def _record_problem(backend: McpBackend, ticket_id: str, problem: str) -> None:
    fields = {
        "tool": "prepare_customer_reply",
        "ticket_id": ticket_id,
        "status": "REJECTED",
        "reasons": [problem],
    }
    backend.answer_audit().append(backend.auth.tenant_id, "customer_reply_refused", fields)


def _prepared(ticket_id: str, result: ReplyProposal) -> ReplyOutcome:
    if result.draft is None:
        next_step = REJECTED_STEP + _hints(result)
        return _outcome(ticket_id, "REJECTED", result.problems, next_step)
    doubts = list(result.draft.doubts)  # labels only: the model never learns the places
    step = PREPARED_STEP.format(reply_id=result.draft.reply_id) + (MARKED_STEP if doubts else "")
    done = _outcome(ticket_id, "PREPARED", doubts, step)
    return done.model_copy(update={"reply": _item(result.draft)})


async def _hand_over(backend: McpBackend, ticket_id: str, reasons: list[str]) -> ReplyOutcome:
    note = await queue_for_human(queue_call(backend, ticket_id, "HITL_PAUSE"), "HITL_PAUSE", {})
    if note.status == "QUEUED":
        done = _outcome(ticket_id, "HANDED_OVER", reasons, HANDED_OVER_STEP)
    else:
        reasons = [*reasons, "handover_note_not_confirmed"]
        done = _outcome(ticket_id, "BLOCKED", reasons, NOT_CONFIRMED_STEP)
    return done.model_copy(update={"handover": note})


def _outcome(ticket_id: str, status: str, reasons: list[str], next_step: str) -> ReplyOutcome:
    values = {"ticket_id": ticket_id, "status": status, "reasons": reasons, "next_step": next_step}
    return ReplyOutcome.model_validate(values)


async def status(backend: McpBackend, view: TicketView) -> ReplyStatus:
    """``view`` proves that the ticket passed the tenant and ACL check."""
    desk, ticket_id = _desk(backend), view.bundle.ticket_id
    items = [_item(d) for d in desk.status(ticket_id)]
    return ReplyStatus(ticket_id=ticket_id, replies=items, next_step=STATUS_STEP)
