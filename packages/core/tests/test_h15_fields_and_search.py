"""Issue #57, points 3, 6 and 7: search words of a form, references, and "there is none"."""

from __future__ import annotations

import pytest
from saf_core.guardrails.sla_math import SlaRules, extract_facts, missing_fields
from saf_core.knowledge.engine import fts_query

FORM = """New ticket created from the web form
Name: Ada Example
E-mail: ada@example.test
Country: Freedonia
Company: Example Limited
Department: Finance
Phone:
Reseller: No
Issue summary: Chart is empty after filtering
Invoice, contract or order number:
Product version: 7.4.1
Operating system: Linux
Severity: High
Plan: Team
Area: Charts
Describe what happened: The chart stays empty when a filter hides the first column.
Steps to reproduce: Open the sample, filter by region, then switch to the bar chart."""


@pytest.mark.parametrize("form", [FORM, " ".join(FORM.split())], ids=["lines", "joined"])
def test_form_labels_do_not_use_up_the_search_words(form: str) -> None:
    query = fts_query(form)
    for word in ("chart", "empty", "filter", "hides", "column", "region", "bar"):
        assert f'"{word}"' in query
    for label in ("reseller", "describe", "severity", "department"):
        assert f'"{label}"' not in query or query.index(label) > query.index("bar")


def test_the_values_of_a_form_are_searched_after_the_problem() -> None:
    query = fts_query(FORM)
    assert query.index('"chart"') < query.index('"finance"') and '"charts"' in query


def test_ordinary_text_with_a_colon_keeps_all_words() -> None:
    assert (
        fts_query("Error: handshake refused\nProxy: none")
        == '"handshake" OR "refused" OR "proxy" OR "none"'
    )


@pytest.mark.parametrize(
    "text",
    [
        "Our licence reference is LIC-20417.",
        "TEST-LIC-20417 is my licence.",
        "Order ORD-5512 was paid.",
        "Invoice number: AB-1042",
        "contract AB-1042 ends in May",
        "Licence ID: XY-77812",
        "ticket no AB-1042",
    ],
)
def test_a_reference_is_no_error_code(text: str) -> None:
    rules = SlaRules(mandatory_fields={"t": ["error_code", "error_id"]})
    assert missing_fields(text, "t", rules) == ["error_code", "error_id"]
    assert not [f for f in extract_facts(text, rules) if f.startswith("error")]


@pytest.mark.parametrize(
    "text",
    [
        "Error ERR-1042 appears",
        "It ends with APP-OOM-7781.",
        "code NET-20 after LIC-20417",
        "SRV-LIMIT-9",
    ],
)
def test_an_error_code_is_still_found(text: str) -> None:
    rules = SlaRules(mandatory_fields={"t": ["error_code"]})
    assert missing_fields(text, "t", rules) == []


FIELDS = SlaRules(
    mandatory_fields={"t": ["error_message", "error_text", "log_files", "screenshot", "os"]}
)


@pytest.mark.parametrize(
    ("text", "answered"),
    [
        ("There is no error message, the window just closes.", {"error_message", "error_text"}),
        ("It closes without any error.", {"error_message", "error_text"}),
        ("We do not see an error message.", {"error_message", "error_text"}),
        ("It doesn't show any error messages", {"error_message", "error_text"}),
        ("I have no log files and no screenshot.", {"log_files", "screenshot"}),
        ("There is an error message.", set()),
        ("I have no idea. The error message is long.", set()),
        ("No, the error message comes later.", set()),
        ("There is no report about the error message.", set()),
    ],
)
def test_none_is_an_answer(text: str, answered: set[str]) -> None:
    missing = set(missing_fields(text, "t", FIELDS))
    assert missing == {"error_message", "error_text", "log_files", "screenshot", "os"} - answered
