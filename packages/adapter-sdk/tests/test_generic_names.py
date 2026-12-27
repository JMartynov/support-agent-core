"""S-02: a value under a name of adapter API 1.x is refused, not silently lost."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from saf_adapter_sdk import (
    AdapterCapabilities,
    CanonicalCustomerContext,
    CanonicalDirectory,
    CanonicalKnowledgeItem,
    CanonicalTicketBundle,
    MetadataPatch,
)
from saf_adapter_sdk.models import RENAMED_FIELDS

TICKET: dict[str, Any] = {
    "ticket_id": "1",
    "subject": "s",
    "status_ref": "1",
    "created_at": "2026-01-01T00:00:00Z",
    "updated_at": "2026-01-01T00:00:00Z",
    "version_token": "v",
}
ITEM: dict[str, Any] = {
    "id": "k",
    "source_type": "article",
    "title": "t",
    "body": "b",
    "visibility": "public",
    "status": "active",
    "language": "en",
    "source_updated_at": "2026-01-01T00:00:00Z",
}
CONTACT = {"contact_ref": "c"}


@pytest.mark.parametrize(
    ("model", "good", "old", "new"),
    [
        (CanonicalTicketBundle, TICKET, "department_ref", "group_ref"),
        (CanonicalTicketBundle, TICKET, "topic_ref", "category_ref"),
        (CanonicalKnowledgeItem, ITEM, "category_ref", "knowledge_category_ref"),
        (CanonicalDirectory, {}, "departments", "groups"),
        (CanonicalDirectory, {}, "topics", "categories"),
        (CanonicalDirectory, {}, "sla_plans", "slas"),
        (CanonicalCustomerContext, CONTACT, "company_ref", "organization_ref"),
        (CanonicalCustomerContext, CONTACT, "open_deal_refs", "open_sales_refs"),
        (MetadataPatch, {}, "department_ref", "group_ref"),
        (AdapterCapabilities, {}, "supports_customer_graph", "supports_customer_context"),
    ],
)
def test_an_old_field_name_is_refused(model: Any, good: dict[str, Any], old: str, new: str) -> None:
    assert (old, new) in RENAMED_FIELDS and new in model.model_fields
    with pytest.raises(ValidationError, match=f"{old} is called {new} since adapter API 2.0"):
        model.model_validate({**good, old: "x"})


def test_a_new_name_that_was_an_old_one_elsewhere_is_accepted() -> None:
    ticket = CanonicalTicketBundle.model_validate({**TICKET, "category_ref": "9"})
    assert ticket.category_ref == "9"


def test_other_unknown_fields_are_still_ignored() -> None:
    ticket = CanonicalTicketBundle.model_validate({**TICKET, "DEBUG_BLOB": "x", "sla_plans": []})
    assert "DEBUG_BLOB" not in ticket.model_dump()


def test_the_old_customer_fact_is_refused() -> None:
    facts = {"discovery_call_candidate": "true"}
    with pytest.raises(ValidationError, match="sales_follow_up_candidate since adapter API 2.0"):
        CanonicalCustomerContext.model_validate({**CONTACT, "facts": facts})


@pytest.mark.parametrize("kind", ["faq", "canned"])
def test_the_old_knowledge_types_are_refused(kind: str) -> None:
    with pytest.raises(ValidationError):
        CanonicalKnowledgeItem.model_validate({**ITEM, "source_type": kind})
