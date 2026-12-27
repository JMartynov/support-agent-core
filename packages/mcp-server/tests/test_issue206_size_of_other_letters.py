"""Issue #206: a result is measured as it is sent, so other alphabets are not cut too early."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mcp_testkit import Harness, entry, text_of, ticket
from saf_adapter_sdk import MAX_OUTPUT_TOKENS, estimate_tokens

LATIN = "The export of orders stops after two minutes with an error on the second screen. "
CYRILLIC = "Экспорт заказов останавливается через две минуты с ошибкой на втором экране. "


@pytest.mark.parametrize("line", [LATIN, CYRILLIC, LATIN + CYRILLIC])
def test_a_long_ticket_is_sent_unescaped_and_stays_under_the_limit(
    tmp_path: Path, line: str
) -> None:
    entries = [
        entry(f"e{n}", "client" if n % 2 else "staff", f"{n} {line * 8}"[:600], n / 20 - 2)
        for n in range(1, 12)
    ]
    h = Harness(tmp_path, [ticket("t1", "Export", line * 4, entries=entries)])
    for part in ("messages", "history"):
        sent = text_of(h.call(f"read_ticket:{part}", {"ticket_id": "t1"}))
        assert "\\u04" not in sent
        result = json.loads(sent)
        assert estimate_tokens(sent) <= MAX_OUTPUT_TOKENS + 50  # the frame around the part
        # The other fields of a ticket take their share too.
        assert sum(len(e["text"]) for e in result[part]["entries"]) > 2500
