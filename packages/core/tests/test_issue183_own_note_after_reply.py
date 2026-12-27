"""Our own note, written after a reply, must not refuse that reply (issue #183). Reply and note may
both restate the request; what the reply said first cannot come from the note. All data is made up.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from h07_testkit import ReplyBench, reply_ticket, run
from saf_core.replies import ReplyRefused

ASKED = (
    "I cannot connect. Does our web space always use the same address for outgoing connections, "
    "and can we reserve one?"
)
RESTATED = "your web space always uses the same IP address for outgoing connections"
REPLY = (
    f"Hello,\n\nyou would like to know whether {RESTATED}. A person is looking at your request.\n\n"
    "Best regards"
)
NOTE = (
    "Customer asks if the web space always uses the same IP address for outgoing connections. "
    "The old proxy in rack seven rewrites the sender of each packet."
)
FINDING = "The old proxy in rack seven rewrites the sender of each packet."


@pytest.fixture
def bench(tmp_path: Path) -> ReplyBench:
    return ReplyBench(tmp_path / "a", ticket=reply_ticket(ASKED))


def own_note(bench: ReplyBench, text: str, name: str = "c1") -> None:
    """The way the program writes and records a note."""
    bench.wait(1)
    before = run(bench.adapter.get_reply_context("t1")).version_token
    note = run(bench.adapter.add_internal_note("t1", text, name))
    bench.desk.record_own_note("t1", note.note_id, (before, note.new_version))
    bench.wait(1)


def test_a_reply_can_be_approved_and_sent_after_our_note(bench: ReplyBench) -> None:
    draft = bench.prepare(REPLY)
    own_note(bench, NOTE)
    bench.send(bench.approve(draft))
    assert bench.sent == [REPLY]


def test_our_note_first_still_refuses_its_words(bench: ReplyBench) -> None:
    own_note(bench, NOTE)
    assert bench.propose(REPLY).problems == ["internal_note_text"]


def test_the_same_reply_can_be_prepared_again(bench: ReplyBench) -> None:
    bench.prepare(REPLY)
    own_note(bench, NOTE)
    assert bench.propose(REPLY).draft is not None


def test_an_edit_keeps_the_words_but_may_not_add_from_the_note(bench: ReplyBench) -> None:
    draft = bench.prepare(REPLY)
    own_note(bench, NOTE)
    copied = REPLY.replace("Best regards", f"{FINDING}\n\nBest regards")
    assert run(bench.desk.edit(draft.reply_id, copied)).problems == ["internal_note_text"]
    changed = REPLY.replace("Best regards", "Kind regards")
    edited = run(bench.desk.edit(draft.reply_id, changed)).draft
    assert edited is not None
    bench.send(bench.approve(edited))
    assert bench.sent == [changed]


def test_a_later_reply_may_not_copy_a_finding(bench: ReplyBench) -> None:
    bench.prepare(REPLY)
    own_note(bench, NOTE)
    assert bench.propose(f"Hello,\n\n{FINDING}").problems == ["internal_note_text"]


def test_a_note_of_a_person_still_counts(bench: ReplyBench) -> None:
    """The desk does not know it, so its words stay internal, whenever it was written."""
    draft = bench.prepare(REPLY)
    bench.wait(1)
    run(bench.adapter.add_internal_note("t1", NOTE, "p1"))
    # While the reply is still stored: a refused approval would remove its text.
    assert bench.propose(REPLY).problems == ["internal_note_text"]
    with pytest.raises(ReplyRefused):
        bench.approve(draft)


def test_words_in_both_a_persons_note_and_ours_stay_internal(bench: ReplyBench) -> None:
    draft = bench.prepare(REPLY)
    own_note(bench, NOTE)
    run(bench.adapter.add_internal_note("t1", NOTE, "p1"))
    # While the reply is still stored: a refused approval would remove its text.
    assert bench.propose(REPLY).problems == ["internal_note_text"]
    with pytest.raises(ReplyRefused):
        bench.approve(draft)


def test_an_older_note_of_ours_still_counts_beside_a_newer_one(bench: ReplyBench) -> None:
    own_note(bench, FINDING, "c1")
    bench.prepare(REPLY)
    own_note(bench, NOTE, "c2")
    assert bench.propose(REPLY).draft is not None
    assert bench.propose(f"Hello,\n\n{FINDING}").problems == ["internal_note_text"]


def test_an_issue_key_in_our_note_stays_internal(bench: ReplyBench) -> None:
    text = REPLY.replace("Best regards", "It is known as abc-1234.\n\nBest regards")
    draft = bench.prepare(text)
    own_note(bench, f"{NOTE} Tracked as ABC-1234.")
    with pytest.raises(ReplyRefused, match="issue_key"):
        bench.approve(draft)


def test_a_cancelled_reply_explains_nothing(bench: ReplyBench) -> None:
    """Its text is gone, so the words count as internal again."""
    draft = bench.prepare(REPLY)
    own_note(bench, NOTE)
    bench.sender.cancel(draft.reply_id)
    assert bench.propose(REPLY).problems == ["internal_note_text"]
