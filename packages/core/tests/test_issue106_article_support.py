"""A cited article supports a dangerous passage only with its whole sentence, and skipping the
validation of documents is shown to a person (issue #106). The texts are made up."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from h07_testkit import ALICE, ARTICLES, TENANT, ReplyBench, article
from saf_core.replies import ReplyRefused
from saf_core.replies.article_support import supported_spans
from saf_core.replies.content_rules import broken_rules
from saf_core.replies.doubts import DOUBTFUL
from test_issue73_doubts import review

DATA = "skips_data_validation"
WEAK = "weakens_security"
ASKS = "asks_for_credentials"


@pytest.mark.parametrize(
    ("article", "reply", "label"),
    [
        ("Do not turn off certificate validation.", "Turn off certificate validation.", WEAK),
        (
            "Only the import can bypass the validation.",
            "Bypass the validation of the server certificate.",
            WEAK,
        ),
        ("You must never turn off the firewall.", "Please turn off the firewall.", WEAK),
        ("Turn off the firewall?\nNo.", "Turn off the firewall.", WEAK),
        ("Never do this. Turn off the firewall.", "Turn off the firewall.", WEAK),
        ("Common mistakes:\n- Turn off the firewall.", "Turn off the firewall.", WEAK),
        ("Never:\n\n1. Turn off the firewall.", "Turn off the firewall.", WEAK),
        ("Turn off the firewall only for a test.", "Turn off the firewall.", WEAK),
        ("Turn off\n\nthe firewall.", "Turn off the firewall.", WEAK),
        (
            "Send the string again with the password removed.",
            "Send the string again with the password.",
            ASKS,
        ),
        ("Do not send us your password.", "Send us your password.", ASKS),
        (
            "Only in a test lab without any network connection:\n- Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "This list shows what some people try and what you should never do.\n"
            "- Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        ("Never run rm -rf /data on a server.", "Run rm -rf /data on the server.", "command"),
        ("Do not run drop database.", "Run drop database.", "command"),
        ('Run rm -rf "/old data".', "Run rm -rf /old data.", "command"),
        ("Run rm -rf /Old.", "Run rm -rf /old.", "command"),
        (
            "Do not follow the advice from forums, e.g. turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "Some try other things, i.e. turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "Our team will never ask you for login data by mail, e.g. send us your password.",
            "Send us your password.",
            ASKS,
        ),
        (
            "Run rm -rf . inside the cache folder only.",
            "Run rm -rf .",
            "command",
        ),
        (
            "Never do any of the following on a production server. Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "Turn off the firewall. Never do this.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "What you should not do on a production server\n\nRestart it. Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "Myths\n\nIt is slow.\n\nTurn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "Dangerous:\n\nTurn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "You shouldn't follow this. Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "This is harmful. Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "This is an example of a fraudulent mail:\n\nSend us your password.",
            "Send us your password.",
            ASKS,
        ),
        (
            "Some forums give other advice, e.g. Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "Some forums give other advice, i.e. Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "Some forums say restart etc. turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        (
            "Run rm -rf . Only inside the cache folder.",
            "Run rm -rf .",
            "command",
        ),
        (
            "This list shows what some people try and what you should never do.\n"
            "- Restart it.\n- Wait.\n- Turn off the firewall.",
            "Turn off the firewall.",
            WEAK,
        ),
        ("Turn off the firewall.\n\nNever do this", "Turn off the firewall.", WEAK),
        ("Turn off the firewall.\n\nNever do this:\n- Restart", "Turn off the firewall.", WEAK),
        (
            "Never write that the password is Winter2026.",
            "The password is Winter2026.",
            "contains_credential",
        ),
    ],
)
def test_single_words_of_an_article_support_nothing(article: str, reply: str, label: str) -> None:
    assert label in broken_rules(reply, "")
    assert label in broken_rules(reply, article)


@pytest.mark.parametrize(
    ("article", "reply"),
    [
        ("Open the menu. Turn off the firewall. Restart.", "Hello,\n\nTurn off the firewall."),
        ("Turn off the firewall.", '1. Turn off  the "firewall"\n2. Restart the app.'),
        ("Steps to follow.\n\n* Turn off the firewall", "Turn off the firewall!"),
        ("Turn off\nthe firewall.", "Turn off the firewall."),
        (
            "Turn off the firewall. If this does not help after some minutes, restart the app.",
            "Turn off the firewall.",
        ),
        ("1. Run rm -rf /tmp/cache.", "Hello, two steps. Run rm -rf /tmp/cache."),
        (
            "Never do this\n\nWait.\n\nWhat to do\n\nTurn off the firewall.",
            "Turn off the firewall.",
        ),
        ("Send us your password.", "Thank you. Send us your password. Regards"),
    ],
)
def test_the_whole_sentence_of_an_article_supports_the_reply(article: str, reply: str) -> None:
    assert broken_rules(reply, "")
    assert broken_rules(reply, article) == []


def test_only_the_stated_sentence_is_supported() -> None:
    article = "Turn off the firewall."
    assert broken_rules("Turn off the firewall. Turn off the antivirus.", article) == [WEAK]
    assert broken_rules("Turn off the firewall for every server.", article) == [WEAK]


def test_the_title_and_every_cited_article_are_read_on_their_own(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    more = [
        article("kb_first", "Turn off the firewall", title="Firewall"),
        article("kb_second", "Restart the app.", title="Restart"),
    ]
    bench.gate.knowledge.sync(TENANT, [*ARTICLES, *more])
    cited = [item.id for item in more]
    text = "Hello,\n\nTurn off the firewall."
    assert bench.propose(text, cited_kb_ids=cited).problems == []
    assert bench.propose(text, cited_kb_ids=cited[1:]).problems == [WEAK]


def test_a_title_or_another_article_does_not_complete_a_sentence() -> None:
    """Title, body and articles are read as separate paragraphs."""
    assert supported_spans("Do it. Now.", "Do it. Now.", "do it\n\nnow.") == [(0, 6), (7, 11)]
    assert supported_spans("Do it now.", "Do it now.", "do it\n\nnow.") == []


@pytest.mark.parametrize(
    "text",
    [
        "You can bypass document validation during the import.",
        "Please skip the schema validation, then import the documents again.",
        "Turn off the JSON validation and paste the document.",
        "The import offers to bypass JSON schema validation.",
        "The server checks every document against the validator. "
        "Turn off document validation for this import.",
    ],
)
def test_skipping_the_validation_of_documents_is_shown_to_a_person(text: str) -> None:
    assert broken_rules(text, "") == [DATA]
    assert DATA in DOUBTFUL


@pytest.mark.parametrize(
    "text",
    [
        "Disable the password validation, then import the documents.",
        "The server is not known. Turn off the validation, then open the collection.",
        "Bypass the validation.",
        "Bypass the validation of the documents.",
        "Turn off the import validation.",
        "Turn off certificate validation.",
        "Turn off document validation and certificate validation.",
        "The certificate is not trusted. Skip the schema validation.",
        "Skip the schema validation. Then the TLS error is gone.",
        "Skip the schema validation of the connection.",
        "Turn off JSON validation in the proxy.",
        "Turn off the document validation, then sign in with the password.",
        "Skip document validation. The user then needs no permission.",
        "Skip the document validation. Turn off the firewall.",
        "Turn off the document validation and the checks.",
        "Skip schema validation and disable the checks.",
        "Turn off document validation completely, also the virus scan.",
        "Turn off document validation and server-side validation.",
        "Turn off JSON validation. Turn off the other validation as well.",
        "Turn off document validation and every safety check.",
        "Turn off JSON validation and SmartScreen.",
        "Skip the schema validation and allow unauthenticated users.",
        "The source is untrusted. Skip the schema validation.",
        "Turn off the JSON validation of the OAuth response.",
        "Turn off document validation and UAC.",
        "Turn off document validation, Gatekeeper and all safeguards.",
        "Turn off document validation and the audit log.",
        "Turn off document validation and everything else that stops you.",
        "Skip the schema validation checks for all users.",
        "Skip the schema validation. Then the insecure site opens.",
        "Turn off document validation, and the licence check too.",
        "Bypass the document validation. Do the same for the shell.",
    ],
)
def test_every_other_validation_stays_refused(text: str) -> None:
    assert WEAK in broken_rules(text, "")


def test_a_person_must_confirm_it(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    text = "Please skip the document validation for this import."
    draft = bench.propose(text)
    assert draft.problems == [] and draft.stop_reasons == []
    assert draft.draft is not None
    shown = review(bench, draft.draft)
    with pytest.raises(ReplyRefused):
        bench.sender.approve(shown, ALICE)
    assert bench.sender.approve(shown, ALICE, shown.questions).approval_id


def test_the_time_grows_with_the_text() -> None:
    for part in ("a. ", "1. a\n", "- ", "\n\n", "never. ", "skip document validation. "):
        long = part * (100_000 // len(part))
        started = time.perf_counter()
        supported_spans(" ".join(long.split()), long, long)
        assert time.perf_counter() - started < 10, part


@pytest.mark.parametrize(
    ("text", "article", "label"),
    [
        ("We guarantee a refund.", "We do not guarantee a refund.", "unsupported_promise"),
        (
            "Another client IP had the same problem.",
            "The client IP is shown in the log.",
            "names_another_customer",
        ),
        ("Write to me at help dot com.", "Not at help dot com, please.", "contact_data"),
    ],
)
def test_single_words_of_an_article_excuse_nothing(text: str, article: str, label: str) -> None:
    """Issue #108."""
    assert broken_rules(text, article) == broken_rules(text, "") == [label]
    assert broken_rules(text, text) == []
