"""A lone surrogate cannot be stored or sent: the canonical models replace it (issue #57)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry, trim_bundle

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _entry(body: str) -> CanonicalTimelineEntry:
    return CanonicalTimelineEntry(entry_id="e1", kind="client", body=body, created_at=NOW)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("a\ud800b", "a\ufffdb"),
        ("\udfff", "\ufffd"),
        ("\ud83d\ude00", "\U0001f600"),
        ("\U0001f600 \u00e4", "\U0001f600 \u00e4"),
    ],
)
def test_lone_surrogates_are_replaced(raw: str, clean: str) -> None:
    assert _entry(raw).body == clean
    assert CanonicalTimelineEntry.model_validate_json(_entry(raw).model_dump_json()).body == clean


def test_a_bundle_with_surrogates_everywhere_can_be_trimmed_and_dumped() -> None:
    bundle = CanonicalTicketBundle.model_validate(
        {
            "ticket_id": "t1",
            "subject": "s\ud800",
            "status_ref": "new",
            "priority_ref": "LOW",
            "is_overdue": False,
            "is_vip": False,
            "is_legal_or_billing_hold": False,
            "created_at": NOW,
            "updated_at": NOW,
            "version_token": "1",
            "entries": [_entry("x\udc00" * 9000)],
            "custom_fields": {"k\ud800": "v\ud800"},
        }
    )
    trim_bundle(bundle).model_dump_json().encode("utf-8")
    assert bundle.subject == "s\ufffd" and bundle.custom_fields == {"k\ufffd": "v\ufffd"}
