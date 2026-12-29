"""Two customers with the same version are no copied text. Found in the live demo: an internal note
was refused, because another ticket had "Studio, version 2.1 on Windows 11" in one sentence."""

from __future__ import annotations

import pytest
from mcp_testkit import ticket
from saf_mcp_server.other_tickets import LABEL, OtherTickets
from test_h16_other_tickets import _with_everything
from test_h16_ticket_search import SearchHarness

OWN = (
    "After each restart of Table Studio they are reset. Version 2026.11.0 on Windows 11.\n"
    "Regards Alex"
)
OTHER = "Sign-in fails in Table Studio version 2026.11.0 on Windows 11 behind the blue gateway"
NOTE = "The widths are reset after each restart of Table Studio. Version 2026.11.0 on Windows 11."


def _seen(text: str) -> OtherTickets:
    tickets = OtherTickets()
    tickets.remember({"ticket_id": "other", "text": text})
    return tickets


def test_two_pieces_of_the_own_ticket_side_by_side_are_no_copy() -> None:
    assert _seen(OTHER).problem(NOTE, "own", OWN, OWN) is None
    assert not _seen(OTHER).is_copied(NOTE, "own", OWN, OWN)


@pytest.mark.parametrize(
    "copied",
    [
        "Table Studio version 2026.11.0 on Windows 11 behind the blue gateway",
        "Sign-in fails in Table Studio version 2026.11.0 on Windows 11",
        OTHER,
    ],
)
def test_a_copied_sentence_around_the_same_version_stays_refused(copied: str) -> None:
    assert _seen(OTHER).problem(f"{NOTE} {copied}.", "own", OWN, OWN) == LABEL


def test_single_words_of_the_own_ticket_do_not_make_a_sentence_free() -> None:
    own = "A crash again. Later the backup was deleted by mistake."
    text = "Crash: the backup was deleted by mistake"
    assert _seen(text).problem(text, "own", own, own) == LABEL


@pytest.mark.parametrize(
    ("copied", "own"),
    [
        (
            "Our production server was hacked last week",
            "Our production server was updated. A colleague's mail was hacked last week.",
        ),
        (
            "We want to cancel our contract and get a refund",
            "We want to cancel our export job. The contract and get a refund page is blank.",
        ),
        (
            "Die Kündigung für unser Büro kommt am Montag",
            "Die Kuendigung für alle. Unser Büro kommt am Montag nicht.",
        ),
    ],
)
def test_a_sentence_put_together_from_own_words_stays_refused(copied: str, own: str) -> None:
    assert _seen(copied).problem(f"Hello,\n{copied}.", "own", own, own) == LABEL


@pytest.mark.parametrize("sign", [". ", ", ", " (", ":\n", "\n\n"])
def test_a_sign_or_a_line_break_sets_the_pieces_apart(sign: str) -> None:
    note = f"Restart of Table Studio{sign}version 2026.11.0 on Windows 11"
    own = OWN.replace("After each restart", "Restart")
    seen = _seen("Seen in Table Studio version 2026.11.0 on Windows 11 today")
    assert seen.problem(note, "own", own, own) is None
    joined = note.replace(sign, " ")
    assert seen.problem(joined, "own", own, own) == LABEL


def test_three_pieces_are_a_copy() -> None:
    own = "The red door. My green lamp. A blue chair."
    text = "red door green lamp blue chair"
    assert _seen(text).problem("red door. green lamp. blue chair", "own", own, own) == LABEL


def test_the_knowledge_gives_no_pieces() -> None:
    assert _seen(OTHER).problem(NOTE, "own", OWN, "Another question") == LABEL


def test_a_reply_through_the_server(tmp_path_factory: pytest.TempPathFactory) -> None:
    tickets = [ticket("t1", "Sign-in", OTHER, number="5501"), ticket("t2", "Widths", OWN)]
    h: SearchHarness = _with_everything(tmp_path_factory.mktemp("s"), tickets, {})
    h.ok("read_ticket:messages", {"ticket_id": "t1"})
    assert LABEL not in h.prepare("t2", NOTE)["reasons"]
    assert h.prepare("t2", f"{NOTE} It is behind the blue gateway: {OTHER}")["reasons"] == [LABEL]
