"""Issue #223: a ticket outside the scopes, already in the database, changes no answer."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mcp_testkit import Harness, ticket

SUBJECT, BODY = "Export stops", "The export of orders stops with E-1042 after two minutes."
PART = "read_ticket:customer"


def customer(tmp_path: Path, scope: str | None, *, others: int = 1) -> dict[str, Any]:
    """The answer for the newest of several equal tickets; the older ones have ``scope`` and
    were opened by a colleague's server that may see them."""
    tmp_path.mkdir(exist_ok=True)
    older = [
        ticket(f"t_old{n}", SUBJECT, BODY, acl_scope=scope, hours=-3, organization_ref=f"org_{n}")
        for n in range(others)
    ]
    h = Harness(tmp_path, [ticket("t_new", SUBJECT, BODY), *older])
    own = h.backend.auth
    h.backend.auth = own.model_copy(update={"acl_scopes": ("l1_support", "enterprise_billing")})
    for one in older:
        h.ok(PART, {"ticket_id": one["ticket_id"]})
    h.backend.auth = own
    return h.ok(PART, {"ticket_id": "t_new"})


@pytest.mark.parametrize("scope", ["l1_support", None])
def test_a_visible_duplicate_is_named(tmp_path: Path, scope: str | None) -> None:
    assert customer(tmp_path, scope)["probable_duplicate_of"] == "t_old0"


def test_hidden_tickets_change_nothing(tmp_path: Path) -> None:
    hidden = customer(tmp_path / "a", "enterprise_billing", others=5)
    assert hidden == customer(tmp_path / "b", "enterprise_billing", others=0)
    assert hidden["probable_duplicate_of"] is None and hidden["cluster_id"] is None
    assert customer(tmp_path / "c", "l1_support", others=5)["cluster_id"]
