"""Issue #159: the overview says what was merged and how many people get a public reply."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import Harness, ticket


def read(tmp_path: Path, **values: Any) -> dict[str, Any]:
    harness = Harness(tmp_path, [ticket("t1", "Door", "It is broken.", **values)])
    return harness.ok("read_ticket:messages", {"ticket_id": "t1"})


def test_an_adapter_that_cannot_tell_gives_unknown(tmp_path: Path) -> None:
    seen = read(tmp_path)
    assert (seen["merged_tickets"], seen["reply_recipients"]) == ("unknown", "unknown")


def test_no_merge_is_an_empty_list(tmp_path: Path) -> None:
    linked = [{"ticket_id": "8", "relation": "linked"}]
    seen = read(tmp_path, is_merge_known=True, related=linked, reply_recipients=1)
    assert (seen["merged_tickets"], seen["reply_recipients"]) == ([], 1)


def test_the_merged_tickets_and_the_number_of_people(tmp_path: Path) -> None:
    other = {"relation": "merged_from"}
    many = [{"ticket_id": str(n), "number": f"77{n}", **other} for n in range(12)]
    seen = read(tmp_path, is_merge_known=True, related=many, reply_recipients=2)
    assert seen["merged_tickets"][1] == {"ticket_id": "1", "number": "771", **other}
    assert (len(seen["merged_tickets"]), seen["merged_tickets_omitted"]) == (10, 2)
    assert seen["reply_recipients"] == 2


ONE = [{"ticket_id": "7", "number": "777", "relation": "merged_from"}]


@pytest.mark.parametrize("shown", [ONE, []])
@pytest.mark.parametrize("is_known", [True, False])
def test_tickets_left_out_are_not_counted_as_none(
    tmp_path: Path, shown: list[dict[str, str]], is_known: bool
) -> None:
    seen = read(tmp_path, related=shown, related_omitted=1, is_merge_known=is_known)
    assert seen["merged_tickets_omitted"] == "unknown"
    assert seen["merged_tickets"] == (shown if shown or is_known else "unknown")
