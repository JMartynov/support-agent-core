"""A reply can wait although the hand-over note failed: the engineer has to know (review 5)."""

from __future__ import annotations

import pytest
from saf_mcp_server.tools_handover import BLOCKED_STEP, LIMIT_STEP, OPEN_STEP


@pytest.mark.parametrize("step", [BLOCKED_STEP, OPEN_STEP, LIMIT_STEP])
def test_the_engineer_is_told_not_to_approve_the_waiting_reply(step: str) -> None:
    assert "not to approve it before the ticket is handed over" in step
