"""Why a ticket goes to a person whatever the reply says, and a reply that repeats another ticket.

Used where a reply is prepared, and where a hand-over note may hold a draft.
"""

from __future__ import annotations

import re

from saf_core.guardrails.normalize import normalize
from saf_core.guardrails.prompt_boundary import detect_prompt_injection
from saf_core.guardrails.text_rules import NOT_ALL_READ
from saf_core.replies.text_shape import fold

from .service import McpBackend, TicketView

#: Separators, digits, and the place where a capital letter starts a new word.
_WORD_BREAK = re.compile(r"[_.+\-\d]|(?<=[a-z])(?=[A-Z])")


def _attachment_names(view: TicketView) -> str:
    """The names as written, folded like the messages, and split into words:
    ``myRefund_form.pdf`` is about a refund."""
    whole = view.bundle.untrimmed or view.bundle
    written = "\n".join(normalize(a.filename) for a in whole.attachments)
    names = f"{written}\n{fold(written)}"
    return f"{names}\n{_WORD_BREAK.sub(' ', names)}"


def known_stops(backend: McpBackend, view: TicketView) -> list[str]:
    """What the whole ticket shows: stop topics in the messages, fields and attachment names, and a
    ticket that was cut or is too long for the rules (issue #58). The desk checks the conversation
    as well."""
    _, stops = backend.stop_signals(view)
    _, in_names = backend.topic_and_stop_topics(_attachment_names(view))
    # As the desk reads the conversation: with disguised letters folded (issue #171).
    folded = fold(view.fields.text)
    _, in_fields = backend.topic_and_stop_topics(folded)
    stops = sorted({*stops, *in_names, *in_fields})
    named = [s if s in NOT_ALL_READ else f"stop_topic:{s}" for s in stops]
    # The desk finds a secret in the conversation itself, but it does not get the fields.
    if set(view.fields.redactions) & set(backend.settings.credential_redaction_kinds):
        named = ["credential_pasted", *named]
    suspicious = view.prompt_injection or detect_prompt_injection(folded)
    return ["prompt_injection", *named] if suspicious else named


def other_ticket_problem(backend: McpBackend, view: TicketView, text: str) -> str | None:
    """H-16: only what this ticket or the knowledge says may be repeated."""
    ticket_id = view.bundle.ticket_id
    known = [view.evidence_text, backend.evidence.for_ticket(ticket_id)]
    return backend.other_tickets.problem(text, ticket_id, "\n".join(known), view.client_text)
