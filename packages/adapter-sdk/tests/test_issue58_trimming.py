"""Issue #58: trimming bounds the subject and keeps the whole text for rules, never in a dump."""

from __future__ import annotations

from datetime import UTC, datetime

from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry, trim_bundle
from saf_adapter_sdk.trimming import MAX_SUBJECT_CHARS, bundle_tokens

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _bundle(subject: str, *bodies: str) -> CanonicalTicketBundle:
    entries = [
        CanonicalTimelineEntry(entry_id=f"e{i}", kind="client", body=b, created_at=NOW)
        for i, b in enumerate(bodies)
    ]
    return CanonicalTicketBundle(
        ticket_id="t1",
        subject=subject,
        status_ref="open",
        created_at=NOW,
        updated_at=NOW,
        version_token="v1",  # noqa: S106 - a version, not a secret
        entries=entries,
    )


def test_a_long_subject_is_cut_and_the_message_stays() -> None:
    whole = _bundle("s" * 9000, "please help")
    trimmed = trim_bundle(whole)
    assert trimmed.entries == whole.entries and bundle_tokens(trimmed) <= 2000
    assert trimmed.subject.startswith("s" * MAX_SUBJECT_CHARS + " [TRUNCATED: ")
    assert trimmed.untrimmed == whole


def test_the_whole_text_is_kept_for_rules_only() -> None:
    trimmed = trim_bundle(_bundle("Question", "old", "x" * 20_000 + "FAR_END"))
    assert trimmed.untrimmed is not None
    assert trimmed.untrimmed.entries[-1].body.endswith("FAR_END")
    assert "FAR_END" not in trimmed.model_dump_json() + repr(trimmed) + str(trimmed.model_dump())


def test_a_bundle_that_fits_is_unchanged() -> None:
    whole = _bundle("s" * 900, "please help")
    assert trim_bundle(whole) is whole and whole.untrimmed is None


def test_trimming_twice_keeps_the_first_text() -> None:
    once = trim_bundle(_bundle("Question", "x" * 20_000 + "FAR_END"))
    twice = trim_bundle(once, max_tokens=500)
    assert twice.untrimmed is not None and twice.untrimmed.entries[-1].body.endswith("FAR_END")
