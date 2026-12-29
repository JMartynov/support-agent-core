"""What should happen next with a ticket: part of the triage in an internal note.

The assistant recommends one step; nothing is done here. The server refuses what contradicts the
ticket, so a colleague who reads only the note is not sent the wrong way.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Annotated, Literal

from pydantic import Field
from saf_adapter_sdk import CanonicalTicketBundle
from saf_core.models import SlaFacts, TriageProposal

NextAction = Literal[
    "person_decides",
    "wait",
    "check_ticket",
    "check_file",
    "ask_customer",
    "reply_solution",
    "hand_over",
]
Information = Literal["complete", "missing", "not_known"]
#: In the order of the choice: the first that fits. The words of the note and of the chat.
LABELS: Mapping[NextAction, str] = {
    "person_decides": "A person decides",
    "wait": "Wait for the customer",
    "check_ticket": "Check the other ticket",
    "check_file": "Check the attached file",
    "ask_customer": "Ask the customer",
    "reply_solution": "Reply with the solution",
    "hand_over": "Hand over to second level",
}
Item = Annotated[str, Field(min_length=1, max_length=120)]


class TicketTriage(TriageProposal):
    """The triage of a chat. Without ``next_action`` it is the one of earlier versions."""

    next_action: NextAction | None = None
    reason: str = Field(default="", max_length=300)
    information: Information | None = None
    missing: list[Item] = Field(default_factory=list, max_length=12)
    after_that: NextAction | None = None

    @property
    def second_level(self) -> bool:
        if self.next_action is None:
            return self.needs_handoff
        return self.next_action == "hand_over"

    def text(self) -> str:
        """Everything the model wrote, for the checks of a note."""
        return "\n".join([self.summary, self.reason, *self.missing])


def _incomplete(triage: TicketTriage) -> list[str]:
    """The parts that belong together."""
    if triage.next_action is None:
        used = triage.reason or triage.information or triage.missing or triage.after_that
        return ["triage.next_action: required with the fields about the next step"] if used else []
    told = triage.information is not None
    fits = (triage.information == "missing") == bool(triage.missing)
    rules = (
        (bool(triage.reason.strip()), "triage.reason: required with next_action"),
        (told, "triage.information: required with next_action"),
        (
            fits or not told,
            'triage.missing: list what is missing, only with information "missing"',
        ),
        (
            triage.after_that != triage.next_action,
            "triage.after_that: another step than next_action expected",
        ),
    )
    return [text for kept, text in rules if not kept]


def _contradictory(triage: TicketTriage) -> list[str]:
    """The next step against the other fields."""
    found = []
    said = "needs_handoff" in triage.model_fields_set
    if said and triage.needs_handoff != triage.second_level:
        found.append('triage.needs_handoff: true only with next_action "hand_over"')
    if triage.next_action == "ask_customer" and triage.information != "missing":
        found.append('triage.information: "missing" expected when the customer is asked')
    return found


def _against_ticket(
    triage: TicketTriage, bundle: CanonicalTicketBundle, sla: SlaFacts
) -> list[str]:
    found = []
    if triage.information == "complete" and (names := _never_said(bundle, sla)):
        said = ", ".join(names)
        found.append(f"triage.information: not complete, the ticket does not say: {said}")
    if triage.next_action == "wait" and _waits_for_us(bundle, sla):
        found.append("triage.next_action: the last customer message is unanswered, so not wait")
    if triage.next_action == "check_file" and not bundle.attachments:
        found.append("triage.next_action: the ticket has no attached file to check")
    if _too_early(triage, bundle):
        found.append(
            "triage.next_action: ask the customer first; with missing information hand_over is "
            "only for priority HIGH or when the customer was already asked"
        )
    return found


def _staff_wrote(bundle: CanonicalTicketBundle) -> bool:
    """Also true when it cannot be told: a long ticket reaches the assistant shortened."""
    whole = bundle.untrimmed or bundle
    if whole.older_entries_omitted or whole.is_source_incomplete:
        return True
    return any(e.kind == "staff" and not e.is_auto_reply for e in whole.entries)


def _never_said(bundle: CanonicalTicketBundle, sla: SlaFacts) -> list[str]:
    """Mandatory facts that are nowhere. They are looked for in the customer's messages only, so
    with a file or an answer of staff the assistant may have found them there."""
    if bundle.attachments or _staff_wrote(bundle):
        return []
    return list(sla.missing_fields)


def _waits_for_us(bundle: CanonicalTicketBundle, sla: SlaFacts) -> bool:
    """After an answer of staff the last message may be only "thanks, I will try it"."""
    unanswered = sla.last_customer_message == "unanswered"
    return unanswered and not sla.client_requested_wait and not _staff_wrote(bundle)


def _too_early(triage: TicketTriage, bundle: CanonicalTicketBundle) -> bool:
    if triage.next_action != "hand_over" or triage.information != "missing":
        return False
    return triage.priority != "HIGH" and not _staff_wrote(bundle)


def problems(triage: TicketTriage, bundle: CanonicalTicketBundle, sla: SlaFacts) -> list[str]:
    """``"triage.<field>: <rule>"`` for each contradiction; never a value that was sent."""
    found = _incomplete(triage)
    if triage.next_action is None:
        return found
    return [*found, *_contradictory(triage), *_against_ticket(triage, bundle, sla)]


def all_missing(triage: TicketTriage, bundle: CanonicalTicketBundle, sla: SlaFacts) -> list[str]:
    """What the assistant misses, and the mandatory facts that it left out."""
    if triage.information != "missing":
        return []
    listed = " ".join(triage.missing).lower().replace("_", " ")
    names = [name.replace("_", " ") for name in _never_said(bundle, sla)]
    return triage.missing + [n for n in names if not re.search(rf"\b{re.escape(n)}\b", listed)]


def note_lines(triage: TicketTriage, reason: str, missing: Sequence[str]) -> list[str]:
    """``reason`` and ``missing`` as they may stand in a note."""
    if triage.next_action is None:
        return []
    information = (triage.information or "not_known").replace("_", " ")
    if missing:
        information += ": " + "; ".join(one_line(item) for item in missing)
    lines = [
        f"Next action: {LABELS[triage.next_action]}",
        f"Reason: {one_line(reason)}",
        f"Information: {information}",
    ]
    if triage.after_that:
        lines.append(f"After that: {LABELS[triage.after_that]}")
    return lines


def one_line(text: str) -> str:
    """So that no text can look like another line of the note."""
    return " ".join(text.split())


def same_in_chat(triage: TicketTriage | None, *, decided_by_person: bool) -> str:
    """Added to the next step of the result, so that the chat and the note agree."""
    if triage is None or triage.next_action is None:
        return ""
    action: NextAction = "person_decides" if decided_by_person else triage.next_action
    return f" Tell the engineer the same next action: {LABELS[action]}."
