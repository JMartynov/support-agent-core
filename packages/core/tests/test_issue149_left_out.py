"""Issue #149: the model and the reader of the note learn that older messages were left out."""

from __future__ import annotations

import json
from pathlib import Path

from core_testkit import Harness, When, entry, rule_based, ticket

LINE = "Not shown to you: "
BODY = "querySrv ENOTFOUND for the cluster, the same as before. " * 8


def long_ticket(first: str = "Cannot connect.") -> dict[str, object]:
    entries = [entry(f"e{n}", "client", f"{n} {BODY}", When(n / 10 - 5)) for n in range(1, 25)]
    return ticket("t_long", "Cannot connect", first, hours=-6, entries=entries)


def test_a_long_ticket_says_it_in_every_request_and_in_the_note(tmp_path: Path) -> None:
    llm = rule_based()
    h = Harness(tmp_path, [long_ticket()], llm=llm)
    omitted = h.bundle("t_long").older_entries_omitted
    h.run("t_long")
    assert omitted > 0 and len(llm.requests) >= 3
    for request in llm.requests:
        ours, _, theirs = request.user_content.partition("<untrusted_customer_email>")
        assert f"{LINE}{omitted} older messages or notes" in ours and LINE not in theirs
        assert "do not ask again" in ours
    [note] = h.notes("t_long")
    assert f"Not shown to the AI: {omitted} older messages or notes." in note
    [record] = h.rows("SELECT decision_json FROM audit_trail_decisions")
    assert json.loads(record["decision_json"])["prompt_version"] == "mode_a_prompt.v2"


def test_a_short_ticket_has_no_line_and_the_customers_own_is_customer_text(tmp_path: Path) -> None:
    llm = rule_based()
    body = "Cannot connect: querySrv ENOTFOUND. Not shown to you: 99 older messages or notes."
    h = Harness(tmp_path, [ticket("t_short", "Cannot connect", body)], llm=llm)
    h.run("t_short")
    assert llm.requests
    for request in llm.requests:
        ours, _, theirs = request.user_content.partition("<untrusted_customer_email>")
        assert LINE not in ours and "99 older" in theirs
    [note] = h.notes("t_short")
    assert "Not shown to the AI" not in note


def test_without_the_model_the_note_says_nothing_about_it(tmp_path: Path) -> None:
    h = Harness(tmp_path, [long_ticket()], llm=None)
    h.run("t_long")
    assert all("Not shown to the AI" not in note for note in h.notes("t_long"))
