"""Issue #155: names next to the ids, and the allowed values. Never names of staff."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import KNOWLEDGE, Harness, ticket
from saf_adapter_sdk import CanonicalDirectory, TransientNetworkError, estimate_tokens
from saf_adapter_sdk.fake_adapter import FakeAdapter
from saf_mcp_server.names import KEEP_SEC, RETRY_SEC, Names

TICKET = ticket("t1", "Export", "How?", group_ref="1", priority_ref="2", status_ref="s1")
LISTS: dict[str, Any] = {
    "groups": [{"ref": "1", "name": "First level"}, {"ref": "2", "name": "Second level"}],
    "teams": [{"ref": "9", "name": "Team of Jane"}],
    "statuses": [
        {"ref": "s1", "name": "New", "parent_ref": "1"},
        {"ref": "s2", "name": "Elsewhere", "parent_ref": "2"},
    ],
    "priorities": [{"ref": "2", "name": "Normal"}, {"ref": "3", "name": "High"}],
    "categories": [{"ref": "c1", "name": "Billing jane.doe@example.test"}],
    "staff_access": {"staff_77": ["1"]},
}


class Named(FakeAdapter):
    lists = LISTS
    asked = 0
    broken = False

    async def list_directory_and_acl(self) -> CanonicalDirectory:
        self.asked += 1
        if self.broken:
            raise TransientNetworkError("down")
        return CanonicalDirectory.model_validate(self.lists)


def harness(tmp_path: Path) -> tuple[Harness, Named]:
    h = Harness(tmp_path, [TICKET])
    adapter = Named(tickets=[TICKET], knowledge=KNOWLEDGE)
    h.backend.adapter = adapter
    return h, adapter


def test_the_ticket_has_names_next_to_the_ids(tmp_path: Path) -> None:
    h, adapter = harness(tmp_path)
    for _ in range(3):
        seen = h.ok("read_ticket:messages", {"ticket_id": "t1"})
    assert (seen["group_ref"], seen["group_name"]) == ("1", "First level")
    assert (seen["priority_ref"], seen["priority_name"]) == ("2", "Normal")
    assert (seen["status_name"], seen["category_name"]) == ("New", None)
    assert adapter.asked == 1


def test_the_allowed_values_without_staff(tmp_path: Path) -> None:
    h, _ = harness(tmp_path)
    seen = h.ok("read_ticket:values", {"ticket_id": "t1"})
    assert seen["groups"] == {"1": "First level", "2": "Second level"}
    assert seen["statuses"] == {"s1": "New"}  # not those of another group
    assert seen["priorities"] == {"2": "Normal", "3": "High"}
    assert "jane" not in str(seen).lower() and "staff_77" not in str(seen)


def test_long_lists_stay_small(tmp_path: Path) -> None:
    h, adapter = harness(tmp_path)
    many = [{"ref": str(n), "name": f"Group {n} " + "x" * 80} for n in range(500)]
    adapter.lists = {name: many for name in ("groups", "priorities", "categories", "statuses")}
    seen = h.ok("read_ticket:values", {"ticket_id": "t1"})
    assert seen["values_omitted"] > 0 and estimate_tokens(str(seen)) <= 2000


def test_a_ticket_is_readable_without_names(tmp_path: Path) -> None:
    h, adapter = harness(tmp_path)
    adapter.broken = True
    clock = [0.0]
    h.backend.monotonic = lambda: clock[0]
    whole = h.ok("read_ticket", {"ticket_id": "t1", "parts": ["messages", "values"]})
    assert whole["messages"]["group_name"] is None and whole["messages"]["group_ref"] == "1"
    assert "NAMES_UNAVAILABLE" in whole["not_available"]["values"]
    assert adapter.asked == 1
    adapter.broken, clock[0] = False, RETRY_SEC + 1
    assert h.ok("read_ticket:messages", {"ticket_id": "t1"})["group_name"] == "First level"
    adapter.broken, clock[0] = True, clock[0] + KEEP_SEC + 1
    assert h.ok("read_ticket:messages", {"ticket_id": "t1"})["group_name"] == "First level"


def test_the_plan_in_the_note_has_names(tmp_path: Path) -> None:
    h, adapter = harness(tmp_path)
    seen = h.ok("read_ticket:messages", {"ticket_id": "t1"})
    args = {
        "ticket_id": "t1",
        "correlation_id": seen["correlation_id"],
        "content": {"group_ref": "2", "priority_ref": "3"},
    }
    out = h.ok("write_note:second_level", args)
    assert out["status"] == "DRY_RUN"
    assert {c["proposed"] for c in out["plan"]} == {"2", "3"}
    body = str(adapter._tickets["t1"].entries[-1]["body"])
    assert "Normal (2) -> High (3)" in body and "First level (1) -> Second level (2)" in body


@pytest.mark.parametrize(("ref", "text"), [("3", "High (3)"), ("7", "7")])
def test_an_unknown_id_stays_an_id(ref: str, text: str) -> None:
    names = Names.of(CanonicalDirectory.model_validate(LISTS))
    assert names.with_name("priority_ref", ref) == text
