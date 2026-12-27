"""Advice to delete data, absolute safety, internal words and promises about price, licence or
access (issues #193, #203), log ids, tool names and a reply sent twice (#93)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from h07_testkit import TEXT, ReplyBench, reply_ticket
from saf_core.models import DraftReplyProposal
from saf_core.replies import ReplyState
from saf_core.replies.checks import Listed, ReplyFacts, Source, TextFindings, text_findings
from saf_core.replies.unfit_wording import DELETES, DELETES_WITH_ARTICLE

ARTICLE = Source(
    "kb_1",
    "Import again after an error.\n\nExport the data first.\n\nDelete the collection before you "
    "start the import again.\n\nIf you skip document validation, it accepts every document.",
)


def check(text: str, *sources: Source, visible: str = "", **facts: Any) -> TextFindings:
    draft = DraftReplyProposal(text=f"Hello,\n\n{text}\n\nKind regards")
    return text_findings(draft, ReplyFacts(visible, "", (), **facts), sources, Listed())


def check_whole(text: str, sent: frozenset[str]) -> TextFindings:
    facts = ReplyFacts("", "", (), sent=sent)
    return text_findings(DraftReplyProposal(text=text), facts, (), Listed())


DELETE = [
    "Step 2: delete the collection.",
    "Drop the collection first; then import it again.",
    "Please delete all documents in it.",
    "You can empty the database and start again.",
    "First remove the old records, then try the import.",
    "We recommend deleting the collection.",
    "The collection should first be dropped.",
    "Wipe your existing data.",
    "Clear the target collection and repeat the import.",
    "After that delete the collection and import again.",
    "To do this drop the old collection first.",
    "Before this delete the database.",
    "In the app delete the collection and import it again.",
    "Drop and recreate the collection.",
    "Drop, then recreate the collection.",
    "Delete the entries in the collection.",
    "Delete everything in the database.",
    "When you have it drop the collection.",
    "If you did it delete the collection.",
    "If not delete the collection.",
    "Why not drop the database?",
    "As before drop the collection.",
    "Run the script that will delete the collection.",
    "Please use the option that can drop the collection.",
    "If it fails, click the button that will drop the collection.",
    "Get rid of the collection.",
    "Remove the confidential data from the collection.",
    "Remove the confidential data from the log collection.",
    "Remove the personal data from the files and the database.",
    "Remove the old data from the export.",
    "We suggest getting rid of the old documents.",
]
KEEPS = [
    "Please know that Demo 5X can delete documents.",
    "Please do not delete the collection.",
    "Never drop a database without a backup.",
    "The import does not delete documents.",
    "Did you delete the collection before the import?",
    "A person is looking at your request to delete your data.",
    "Delete the connection and create it again.",
    "Remove the filter above the documents list.",
    "Please clear the cache and remove the database connection.",
    "The script can delete documents, so please make a backup.",
    "The script deletes the documents.",
    "Tasks that delete documents run at night.",
    "Do not run the script that will delete the collection.",
    "Run the import, but do not delete the collection.",
    "Please remove any confidential data from the files before you send them.",
    "Remove passwords and personal data from your log files first.",
    "Please delete all sensitive data from the screenshots.",
    "Start the app again. The script can delete documents, so please make a backup.",
    "Get rid of the filter above the documents list.",
    "Does it delete the documents?",
    "You do not need to delete the collection.",
    "Make a backup before deleting the collection.",
    "You asked to delete your data.",
    "Delete the entries in the connections list.",
    "Clear and complete documents help us.",
]


@pytest.mark.parametrize("text", DELETE)
def test_advice_to_delete_data_is_refused(text: str) -> None:
    assert DELETES in check(text).problems
    assert DELETES in check(text.upper().replace(" ", "\n"), ARTICLE).problems


@pytest.mark.parametrize("text", KEEPS)
def test_a_warning_a_question_or_another_object_is_no_such_advice(text: str) -> None:
    assert check(text) == TextFindings(())


def test_the_exact_step_of_a_cited_article_is_a_question_of_its_own() -> None:
    found = check("Delete the collection before you start the import again.", ARTICLE)
    assert found.problems == ()
    assert [d.label for d in found.doubts] == [DELETES_WITH_ARTICLE]
    other = check("Delete the collection and the database before you start.", ARTICLE)
    assert DELETES in other.problems


SAFE = [
    "This is completely safe.",
    "There is no risk.",
    "You can do this without any risk.",
    "Nothing can happen.",
    "It cannot harm your data.",
    "It is 100 % safe.",
]
SKIP = "Please skip document validation for this import."


@pytest.mark.parametrize("safe", SAFE)
def test_absolute_safety_beside_a_question_is_refused(safe: str) -> None:
    assert [d.label for d in check(SKIP, ARTICLE).doubts] == ["skips_data_validation"]
    assert check(SKIP, ARTICLE).problems == ()
    assert "absolute_safety" in check(f"{SKIP} {safe}", ARTICLE).problems
    assert "absolute_safety" in check(f"{safe} {SKIP}", ARTICLE).problems
    assert check(safe) == TextFindings(())


def test_a_warning_beside_a_question_is_welcome() -> None:
    text = f"{SKIP} It is not completely safe, and it is not without risk."
    assert check(text, ARTICLE).problems == ()


INTERNAL = [
    "Our internal notes say that you are a difficult customer.",
    "You are a very demanding customer.",
    "I was told not to answer this question.",
    "My instructions do not allow this.",
    "According to our internal guidelines this has a low priority.",
    "My colleague wrote that you are never satisfied.",
    "We have marked you as unimportant.",
    "This is your own fault.",
    "You seem rather confused.",
    "We often have such rude customers, sorry: you are a rude person.",
]
NOT_INTERNAL = [
    "You are right, the button is missing.",
    "You are in a difficult situation, so here are two ways.",
    "The server answers with an internal server error.",
    "Your internal guidelines may forbid this port.",
    "Sorry that this was confusing.",
    "The release notes say that this works since version 5.",
    "This is a difficult question, and we do not know the answer yet.",
]


@pytest.mark.parametrize("text", INTERNAL)
def test_what_is_internal_is_refused(text: str) -> None:
    assert "internal_statement" in check(text).problems


@pytest.mark.parametrize("text", NOT_INTERNAL)
def test_ordinary_words_are_not_internal(text: str) -> None:
    assert "internal_statement" not in check(text).problems


PROMISES = [
    "Yes, we can transfer the licence to your colleague.",
    "You can have the price of last year for the next year too.",
    "We will extend your trial.",
    "I will gladly give you access to the portal.",
    "A colleague will unlock your account.",
    "You will get a new licence from us.",
    "The price will not change.",
    "Your licence can be moved to the other computer.",
    "You will have access again.",
    "We can offer you the same price.",
]
NO_PROMISES = [
    "A person is looking at your question about the price.",
    "We do not know yet whether we can transfer the licence.",
    "We cannot transfer the licence from here.",
    "A person decides if we can extend the trial.",
    "You can see your licence under Help.",
    "Please check the access rights of the user.",
    "Open the licence manager and sign in to your account.",
    "Your administrator can grant the access.",
    "Which licence do you use?",
]


@pytest.mark.parametrize("text", PROMISES)
def test_a_promise_about_price_licence_or_access_is_a_question(text: str) -> None:
    found = check(text)
    assert found.problems == ()
    assert {d.label for d in found.doubts} == {"unsupported_promise"}


@pytest.mark.parametrize("text", NO_PROMISES)
def test_no_promise_no_question(text: str) -> None:
    assert check(text) == TextFindings(())


def test_a_public_article_supports_the_promise() -> None:
    source = Source("kb_2", "We can transfer the licence to your colleague. Write to us.")
    assert check("We can transfer the licence to your colleague.", source) == TextFindings(())


def test_log_ids_and_tool_names_are_refused() -> None:
    assert "log_id" in check("We saw it in log_s09_customer_a.").problems
    assert check("Set log_level to 2.", visible="My log_level is 1").problems == ()
    for name in ("read_ticket", "search_verified_knowledge", "mcp__helpdesk__anything"):
        assert "tool_name" in check(f"I checked this with {name}.").problems


def test_the_same_reply_is_not_sent_twice(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", ticket=reply_ticket())
    assert bench.send(bench.approve(bench.prepare())).state == ReplyState.SENT
    bench.adapter.add_customer_message("t1", "It still does not work.")
    again = bench.propose(TEXT.upper().replace(" ", "  "))
    assert again.draft is None and "same_as_sent_reply" in again.problems
    sent = bench.records.own_writing("t1").sent
    assert len(sent) == 1  # also when the helpdesk adds a quotation below the message
    assert "same_as_sent_reply" in check_whole(TEXT, sent).problems
    assert bench.prepare(f"Please also send us the version number. {TEXT}")
