"""T-12 review round 5 (R5-1a): trimming never drops the newest customer/staff entry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from saf_adapter_sdk import CanonicalTicketBundle, trim_bundle
from saf_adapter_sdk.trimming import bundle_tokens

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _entry(entry_id: str, size: int, minute: int, agent: bool = False) -> dict[str, Any]:
    return {
        "entry_id": entry_id,
        "kind": "internal_note" if agent else "client",
        "body": "y" * size,
        "created_at": NOW + timedelta(minutes=minute),
        "is_agent_action": agent,
    }


def _bundle(*entries: dict[str, Any]) -> CanonicalTicketBundle:
    return CanonicalTicketBundle.model_validate(
        {
            "ticket_id": "t1",
            "subject": "s",
            "status_ref": "o",
            "version_token": "1",
            "created_at": NOW,
            "updated_at": NOW,
            "entries": list(entries),
        }
    )


def test_large_reply_before_the_bot_note_is_kept_and_cut() -> None:
    """[e0, R (8,000 chars), N]: R survives (cut if needed); e0 and N go first."""
    bundle = _bundle(_entry("e0", 3000, 0), _entry("R", 8000, 1), _entry("N", 3000, 2, True))
    trimmed = trim_bundle(bundle)
    assert bundle_tokens(trimmed) <= 2000
    assert [e.entry_id for e in trimmed.entries] == ["R"]
    assert "[TRUNCATED: " in trimmed.entries[0].body
    assert trimmed.older_entries_omitted == 2


def test_newest_customer_entry_and_the_bot_note_both_kept_when_they_fit() -> None:
    bundle = _bundle(_entry("e0", 6000, 0), _entry("R", 2000, 1), _entry("N", 1500, 2, True))
    trimmed = trim_bundle(bundle)
    assert [e.entry_id for e in trimmed.entries] == ["R", "N"]
    assert trimmed.older_entries_omitted == 1


def test_only_agent_notes_keeps_the_newest_one() -> None:
    bundle = _bundle(_entry("N1", 8000, 0, True), _entry("N2", 8000, 1, True))
    trimmed = trim_bundle(bundle)
    assert trimmed.entries[-1].entry_id == "N2" and bundle_tokens(trimmed) <= 2000


def test_human_internal_note_is_not_protected() -> None:
    """R7-1: [e0, N, R (8.7k), H] -> the customer reply R survives, not the staff note H."""
    human = _entry("H", 3000, 3)
    human["kind"] = "internal_note"
    bundle = _bundle(_entry("e0", 3000, 0), _entry("N", 3000, 1, True), _entry("R", 8700, 2), human)
    trimmed = trim_bundle(bundle)
    assert [e.entry_id for e in trimmed.entries] == ["R"]
