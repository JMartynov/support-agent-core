"""What the approver of a ticket change sees (issue #102): a review in, lines out. Every value from
the helpdesk is framed, so it cannot imitate a line of this module. Nothing of this is logged."""

from __future__ import annotations

from saf_adapter_sdk import FieldChange

from ..replies.screen import field_lines
from .applier import ChangeReview

TITLES = {
    "status_ref": "Status",
    "priority_ref": "Priority",
    "group_ref": "Group",
    "assigned_staff_ref": "Person",
}


#: A longer name could push what follows it out of sight.
NAME_CHARS = 100


def _value_lines(review: ChangeReview, field: str, label: str, ref: str | None) -> list[str]:
    """The id first and on a line of its own: a name can pretend to hold another id."""
    if not ref:
        return [f"{label}: none"]
    known = review.display.staff_names if field == "assigned_staff_ref" else review.names.get(field)
    name = (known or {}).get(ref) or "(not known)"
    lines = [*field_lines(f"{label} id", ref), *field_lines(f"{label} name", name, NAME_CHARS)]
    if field == "status_ref":
        lines.append(f"{label} state: {review.display.status_states.get(ref, 'not known')}")
    return lines


def _change_lines(review: ChangeReview, change: FieldChange) -> list[str]:
    states = review.display.status_states
    closes = change.field == "status_ref" and states.get(change.new_value) == "closed"
    return [
        f"{TITLES.get(change.field, change.field)}:",
        *_value_lines(review, change.field, "NOW", change.old_value),
        *_value_lines(review, change.field, "NEW", change.new_value),
        *(["This closes the ticket."] if closes else []),
    ]


def review_lines(review: ChangeReview) -> list[str]:
    draft, display = review.draft, review.display
    target = "TEST system" if display.is_test_target else "LIVE HELPDESK"
    changes = [line for change in review.plan.changes for line in _change_lines(review, change)]
    warnings = [f"Look twice: {draft.warnings}"] if draft.warnings else []
    return [
        f"Change {draft.change_id}",
        *field_lines("Ticket", draft.ticket_id),
        *field_lines("Topic", review.subject),
        "",
        f"{len(review.plan.changes)} changes, all or none:",
        *changes,
        "",
        *warnings,
        "The helpdesk may react with its own rules, for example alerts to staff, or a closed",
        "ticket that opens again when it moves to another group.",
        *field_lines("Target", target),
        *field_lines("System", display.system or "not reported by the adapter"),
    ]
