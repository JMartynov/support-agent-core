"""Issue #86: the reference of a message is internal; no tool answer and no record shows it."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from copy import deepcopy
from pathlib import Path

from mcp_testkit import CLEAN, Harness
from test_h01_ledger import _propose, _ready

REF = "REF-4711"
PARTS = ("messages", "history", "times", "values")


def test_no_tool_answer_and_no_record_shows_the_reference(tmp_path: Path) -> None:
    raw = deepcopy(CLEAN)
    raw["entries"][0]["message_ref"] = REF
    h = Harness(tmp_path, [raw])
    answers = [h.ok(f"read_ticket:{part}", {"ticket_id": "t_clean"}) for part in PARTS]
    answers.append(_propose(h, _ready(h)))
    assert "message_ref" not in str(answers) and REF not in str(answers)
    assert REF not in str(h.notes("t_clean"))
    with closing(sqlite3.connect(h.backend.db.path)) as conn:
        assert REF not in "\n".join(conn.iterdump())
