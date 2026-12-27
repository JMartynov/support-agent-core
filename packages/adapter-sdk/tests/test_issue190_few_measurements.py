"""Issue #190: a very long ticket is trimmed with few measurements, and the result is the same."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry, trim_bundle, trimming

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _entry(number: int, *, note: bool = False) -> CanonicalTimelineEntry:
    return CanonicalTimelineEntry(
        entry_id=f"e{number:05}",
        kind="internal_note" if note else "client",
        body=f"short {number:05}",
        created_at=NOW + timedelta(minutes=number),
    )


def _bundle(messages: int, notes: int = 0) -> CanonicalTicketBundle:
    entries = [_entry(n) for n in range(messages)]
    entries += [_entry(n, note=True) for n in range(messages, messages + notes)]
    return CanonicalTicketBundle(
        ticket_id="t1",
        subject="Question",
        status_ref="open",
        created_at=NOW,
        updated_at=NOW,
        version_token="v1",  # noqa: S106 - a version, not a secret
        entries=entries,
    )


@pytest.mark.parametrize("notes", [0, 1000, 1999])
def test_a_very_long_ticket_is_measured_a_few_times_only(
    monkeypatch: pytest.MonkeyPatch, notes: int
) -> None:
    """Each measurement writes the whole ticket as JSON, and the server waits meanwhile."""
    measured: list[int] = []
    real = trimming.bundle_tokens

    def counting(bundle: CanonicalTicketBundle) -> int:
        measured.append(len(bundle.entries))
        return real(bundle)

    monkeypatch.setattr(trimming, "bundle_tokens", counting)
    trimmed = trim_bundle(_bundle(2000 - notes, notes))
    assert trimmed.older_entries_omitted + len(trimmed.entries) == 2000
    assert 0 < len(measured) <= 15
    assert max(measured[1:]) <= 100  # only the first one measures the whole ticket


@pytest.mark.parametrize("messages", [2, 25, 26, 27, 28, 29, 30, 300])
def test_as_many_of_the_newest_messages_as_fit_stay(messages: int) -> None:
    whole = _bundle(messages)
    trimmed = trim_bundle(whole)
    omitted = trimmed.older_entries_omitted
    assert trimmed.entries == whole.entries[omitted:]
    assert trimming.bundle_tokens(trimmed) <= trimming.MAX_OUTPUT_TOKENS
    if omitted:
        more = {"entries": whole.entries[omitted - 1 :], "older_entries_omitted": omitted - 1}
        one_more = trimmed.model_copy(update=more)
        assert trimming.bundle_tokens(one_more) > trimming.MAX_OUTPUT_TOKENS


def test_the_newest_message_stays_and_then_the_newest_notes() -> None:
    whole = _bundle(3, notes=300)
    trimmed = trim_bundle(whole)
    kept = len(trimmed.entries)
    assert kept > 2
    assert trimmed.entries == [whole.entries[2], *whole.entries[-(kept - 1) :]]
