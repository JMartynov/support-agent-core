"""Who owns the ticket and when staff last wrote, so that two people do not answer it.

No name and no id of a colleague is given to the model here. An entry that this agent wrote is no
activity of a person, and a reply that a person approved here and this installation sent is none of
a colleague. What is not visible, such as a colleague who is reading the ticket now, is
never denied.
"""

from __future__ import annotations

from datetime import timedelta

from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry
from saf_core.ticket_rules import is_own_note

from .models import Owner, StaffActivity, WrittenBy
from .service import McpBackend

#: The helpdesk itself, for example its note about a new owner.
SYSTEM = "system"
WHO = {"colleague": "A colleague", "unknown": "Somebody of the staff (a colleague or the engineer)"}


def _same_id(ref: str, plain: str) -> bool:
    """Some connectors put a kind before an id (``staff:7``, ``msg:12``)."""
    return ref == plain or ref.endswith(f":{plain}")


def _by_a_person(entry: CanonicalTimelineEntry, sent_here: tuple[str, ...]) -> bool:
    if entry.kind == "client" or entry.is_auto_reply or entry.author_ref == SYSTEM:
        return False
    if entry.kind == "staff" and any(_same_id(entry.entry_id, ref) for ref in sent_here):
        return False
    return not is_own_note(entry.body, entry.is_agent_action)


def _writer(entry: CanonicalTimelineEntry, staff_ref: str | None) -> WrittenBy:
    if staff_ref is None or entry.author_ref is None:
        return "unknown"
    return "you" if _same_id(entry.author_ref, staff_ref) else "colleague"


def owner(bundle: CanonicalTicketBundle, staff_ref: str | None) -> Owner:
    ref = bundle.assigned_staff_ref
    if ref is None:
        return "none" if bundle.assigned_team_ref is None else "team"
    if staff_ref is None:
        return "somebody"
    return "you" if _same_id(ref, staff_ref) else "colleague"


def _newest(entries: list[CanonicalTimelineEntry]) -> CanonicalTimelineEntry | None:
    return max(entries, key=lambda e: (e.created_at, e.entry_id), default=None)


def _hint(backend: McpBackend, by_people: list[CanonicalTimelineEntry]) -> str | None:
    """A later entry of the engineer does not hide the colleague's."""
    staff_ref, now = backend.auth.staff_ref, backend.now()
    last = _newest([e for e in by_people if _writer(e, staff_ref) != "you"])
    if last is None or now - last.created_at > timedelta(minutes=backend.colleague_recent_min):
        return None
    minutes = max(int((now - last.created_at).total_seconds() // 60), 0)
    who = WHO[_writer(last, staff_ref)]
    return f"{who} wrote on this ticket {minutes} minutes ago. Tell the engineer first."


def staff_activity(backend: McpBackend, bundle: CanonicalTicketBundle) -> StaffActivity:
    whole, staff_ref = bundle.untrimmed or bundle, backend.auth.staff_ref
    owned = owner(whole, staff_ref)
    desk = backend.replies
    sent_here = desk.records.sent_messages(bundle.ticket_id) if desk is not None else ()
    by_people = [e for e in whole.entries if _by_a_person(e, sent_here)]
    last = _newest(by_people)
    if last is None:
        incomplete = whole.older_entries_omitted or whole.is_source_incomplete
        return StaffActivity(owner=owned, last_entry="unknown" if incomplete else "none_found")
    return StaffActivity(
        owner=owned,
        last_entry="reply" if last.kind == "staff" else "internal_note",
        last_entry_at=last.created_at,
        written_by=_writer(last, staff_ref),
        hint=_hint(backend, by_people),
    )
