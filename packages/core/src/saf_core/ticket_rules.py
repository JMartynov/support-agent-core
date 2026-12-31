"""What both ways of working conclude from the same ticket: the automatic run
(``fsm.runner``) and the interactive tools (``saf_mcp_server.service``). One place, so that a rule
cannot be strict in one way and missing in the other.
"""

from __future__ import annotations

from collections.abc import Iterable

from saf_adapter_sdk import CanonicalTicketBundle

from .guardrails.decoding import left_out, rule_text
from .guardrails.prompt_boundary import detect_prompt_injection
from .policy.engine import PolicyRules, riskier, topic_risk

#: The first line of every note that this program writes.
NOTE_HEADER = "[Support Agent — internal note, not visible to the customer]"


def is_own_note(text: str, is_agent_action: bool = False) -> bool:
    """A note that a Support Agent wrote, or a pasted copy of one: never evidence, or a proposal
    could cite what an earlier proposal invented. Ask only for internal notes: a customer can
    write the header, too, and must not hide a message with it."""
    return is_agent_action or NOTE_HEADER in text


def without_own_notes(bundle: CanonicalTicketBundle) -> list[tuple[str, str]]:
    """``(entry id, body)`` of everything that people wrote, in the order of the ticket."""
    return [
        (e.entry_id, e.body)
        for e in bundle.entries
        if not e.is_agent_action and not (e.kind == "internal_note" and is_own_note(e.body))
    ]


def has_hidden_instructions(whole: CanonicalTicketBundle, more: Iterable[str] = ()) -> bool:
    """In the subject, in messages, in colleagues' notes and in file names, as written and as the
    rules read them. ``more``: the texts that the caller has prepared."""
    bodies = [body for _, body in without_own_notes(whole)]
    names = [a.filename for a in whole.attachments]
    written = [whole.subject, *bodies, *names]
    return any(
        detect_prompt_injection(text)
        for text in (
            "\n".join(written),
            "\n".join(map(rule_text, written)),
            "\n".join(map(left_out, bodies)),
            *more,
        )
    )


def agreed_topic(found: str | None, proposed: str | None, rules: PolicyRules) -> str | None:
    """The topic of the model can only raise the risk of the topic that the configured words find
    in the customer's text. With the same risk the model's topic counts."""
    if found is None or proposed is None:
        return proposed or found
    return found if riskier(topic_risk(found, rules), topic_risk(proposed, rules)) else proposed
