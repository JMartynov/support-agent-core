"""An engineer types the number that people see, and the tools take the ticket's id."""

from __future__ import annotations

from pathlib import Path

import pytest
from mcp_testkit import CLEAN, Harness, list_tools, run_sync, text_of, ticket
from saf_core.replies.models import ReplyState
from saf_mcp_server.chat import guide
from saf_mcp_server.tools_reply import STATUS_STEP
from test_h07_reply_tools import ReplyHarness
from test_h16_ticket_search import SearchHarness

HIDDEN, MISSING = "t_hidden", "t_absent"


def not_found(h: Harness, ticket_id: str) -> str:
    result = h.call("read_ticket", {"ticket_id": ticket_id})
    assert result.is_error
    return text_of(result).replace(ticket_id, "ID")


@pytest.mark.parametrize("with_search", [True, False])
def test_a_number_is_looked_up_only_where_there_is_a_search(
    tmp_path: Path, with_search: bool
) -> None:
    tickets = [CLEAN, ticket(HIDDEN, "Invoice", "Seat count?", acl_scope="enterprise_billing")]
    h = (SearchHarness if with_search else ReplyHarness)(tmp_path, tickets)
    answer = not_found(h, HIDDEN)
    assert answer == not_found(h, MISSING), "a hidden and a missing ticket differ"
    assert "acl_scopes" in answer
    for text in (answer, str(h.server.instructions)):
        assert ("find_tickets" in text) == with_search
        assert ("gave a number" in text) == with_search


def test_the_tools_ask_for_the_id_and_not_for_the_number(tmp_path: Path) -> None:
    tools = {tool.name: tool for tool in run_sync(list_tools(SearchHarness(tmp_path).server))}
    about = tools["read_ticket"].input_schema["properties"]["ticket_id"]["description"]
    assert about == "The ticket's id, as find_tickets returns it."


def test_the_next_step_after_preparing_names_the_reply(tmp_path: Path) -> None:
    done = ReplyHarness(tmp_path, [CLEAN]).prepare("t_clean")
    step = done["next_step"]
    assert f"saf-cli reply approve --reply-id {done['reply']['reply_id']} " in step
    assert "Nothing was sent" in step and "do not run this command" in step


def test_the_status_explains_every_state_and_no_other() -> None:
    named = {word.strip(".:,") for word in STATUS_STEP.split()}
    assert {word for word in named if word.isupper() and len(word) > 3} == set(ReplyState)


def test_the_guide_calls_only_that_missing_which_is_not_there() -> None:
    def missing(*tools: str) -> str:
        return guide(tools).split("- Not available: ")[1].split(".")[0]

    assert "search in past tickets, source code" in missing()
    assert "past tickets" not in missing("find_tickets") and "source code" in missing(
        "find_tickets"
    )
    assert "source code" not in missing("ask_internal_source")
