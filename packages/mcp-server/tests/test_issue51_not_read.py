"""Connector issue #51: the engineer sees first that a part of the ticket was never read."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import Harness, ticket
from saf_adapter_sdk import CanonicalTicketBundle
from saf_mcp_server.chat import derived_stage
from saf_mcp_server.tools_read import NOT_READ, READ_IT_YOURSELF

NOTE = "This ticket has a conversation that was not read."


def read(tmp_path: Path, **fields: Any) -> dict[str, Any]:
    harness = Harness(tmp_path, [ticket("t1", "Export", "How do I export a table?", **fields)])
    return harness.ok("read_ticket:messages", {"ticket_id": "t1"})


@pytest.mark.parametrize(("note", "shown"), [(NOTE, NOTE), (None, NOT_READ)])
def test_it_stands_above_the_messages(tmp_path: Path, note: str | None, shown: str) -> None:
    found = read(tmp_path, is_source_incomplete=True, unread_note=note)
    assert found["not_read"] == f"{shown} {READ_IT_YOURSELF}"
    names = list(found)
    assert names.index("not_read") < names.index("subject") < names.index("entries")


def test_a_complete_ticket_says_nothing(tmp_path: Path) -> None:
    assert read(tmp_path, unread_note=NOTE).get("not_read") is None


@pytest.mark.parametrize("last", ["client", "staff"])
def test_the_stage_does_not_say_that_the_customer_is_next(last: str) -> None:
    entry = {"entry_id": "e1", "kind": last, "body": "Text.", "created_at": "2026-09-01T10:00:00Z"}
    bundle = CanonicalTicketBundle.model_validate(
        {
            "ticket_id": "t1",
            "subject": "Export",
            "status_ref": "open",
            "created_at": "2026-09-01T10:00:00Z",
            "updated_at": "2026-09-01T10:00:00Z",
            "version_token": "v1",
            "entries": [entry],
        }
    )
    assert derived_stage(bundle) != "waiting_on_us"
    marked = bundle.model_copy(update={"is_source_incomplete": True})
    assert derived_stage(marked) == "waiting_on_us"
