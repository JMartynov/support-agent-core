"""T-12 review round 6 nit: Mode B keys a message by its entry_id, not its (cut) body."""

from __future__ import annotations

from datetime import UTC, datetime

from saf_adapter_sdk import CanonicalTicketBundle
from saf_mcp_server.service import last_message_hash

NOW = datetime(2026, 6, 1, tzinfo=UTC)


def _bundle(body: str, version: str) -> CanonicalTicketBundle:
    return CanonicalTicketBundle.model_validate(
        {
            "ticket_id": "t1",
            "subject": "s",
            "status_ref": "o",
            "version_token": version,
            "created_at": NOW,
            "updated_at": NOW,
            "entries": [{"entry_id": "m1", "kind": "client", "body": body, "created_at": NOW}],
        }
    )


def test_message_hash_ignores_a_bundle_dependent_body_cut() -> None:
    full = "x" * 9000
    cut = full[:5000] + " [TRUNCATED: 4000 bytes omitted]"  # the same message, trimmed differently
    assert last_message_hash(_bundle(full, "1")) == last_message_hash(_bundle(cut, "2"))
