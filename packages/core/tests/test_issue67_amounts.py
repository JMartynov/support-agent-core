"""Issue #67: amounts in other currencies are hard entities; common words are not."""

from __future__ import annotations

import pytest
from saf_core.guardrails.grounding import entity_kind, extract_entities, ungrounded


@pytest.mark.parametrize("text", ["CHF 49", "49 CHF", "1,200.50 SEK", "49 bucks", "49 €", "£ 5"])
def test_an_amount(text: str) -> None:
    (found,) = extract_entities(f"It costs {text}, once.")
    assert found == text and entity_kind(found) == "amount"
    assert ungrounded([found], "It costs a lot.") == [found]
    assert ungrounded([found], f"You wrote {text}.") == []


@pytest.mark.parametrize("text", ["Please try 5 times", "node.js 20", "cad 12 file", "3 inroads"])
def test_no_amount(text: str) -> None:
    assert extract_entities(text) == []
