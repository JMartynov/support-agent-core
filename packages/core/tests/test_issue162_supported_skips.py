"""What a cited article says about an import and the validation of documents is shown to a person,
also when it is reworded; everything else stays refused (issue #162). The texts are made up."""

from __future__ import annotations

from pathlib import Path

import pytest
from h07_testkit import ALICE, ARTICLES, TENANT, ReplyBench, article
from saf_core.replies import ReplyRefused
from saf_core.replies.content_rules import broken_rules
from saf_core.replies.text_shape import fold
from test_issue73_doubts import review

DATA = "skips_data_validation"
WEAK = "weakens_security"
CSV = "The CSV import can bypass document validation."
BSON = (
    "Choose the import type first. Only the BSON import type can bypass document validation. "
    "The JSON import cannot."
)
FOLDER = (
    "Import a folder\n\nWhen you import a folder, you can skip schema validation in the last step."
)


def rules(reply: str, cited: str) -> list[str]:
    return broken_rules(fold(reply), fold(cited))


@pytest.mark.parametrize(
    ("cited", "reply"),
    [
        (CSV, "Only the CSV import can bypass document validation."),
        (CSV, "The CSV import can bypass document validation if you select the option."),
        (CSV, "The CSV import can bypass document validation in the target collection."),
        (
            CSV,
            (
                "With the CSV import you can bypass document validation when you write to an "
                "existing collection."
            ),
        ),
        (
            CSV,
            (
                "Yes, the CSV import lets you bypass document validation for the documents of this "
                "file."
            ),
        ),
        (CSV, "The CSV import bypasses document validation only if the option is selected."),
        (
            CSV,
            (
                "You can use the CSV import, which can bypass document validation while it writes "
                "the data."
            ),
        ),
        (
            CSV,
            (
                "The CSV import can bypass document validation, so documents that do not match the "
                "schema are stored as well."
            ),
        ),
        (
            CSV,
            (
                "If you choose the CSV import, you can bypass document validation by ticking the "
                "checkbox in the dialog."
            ),
        ),
        (CSV, "The CSV import can bypass document validation, but this is not the default."),
        (CSV, "The CSV import can bypass document validation (see the option in the last step)."),
        (CSV, "The CSV import is able to bypass the document validation of the target collection."),
        (BSON, "The BSON import type can bypass document validation, the JSON import cannot."),
        (
            BSON,
            (
                "Only the BSON import can bypass document validation; other import types always "
                "apply the validator."
            ),
        ),
        (BSON, "Only that import type can bypass document validation in the target collection."),
        (
            BSON,
            (
                "The BSON import can bypass document validation, whereas the JSON import can't do "
                "that."
            ),
        ),
        (
            BSON,
            (
                "Please use the BSON import. It can bypass document validation if you enable the "
                "option."
            ),
        ),
        (
            BSON,
            (
                "Of the import types, only BSON import can bypass document validation during the "
                "import into your collection."
            ),
        ),
        (BSON, "BSON import can bypass document validation, JSON import does not support this."),
        (
            BSON,
            (
                "According to our article, the BSON import can bypass document validation for "
                "existing collections."
            ),
        ),
        (
            BSON,
            (
                "To store these documents anyway, use the BSON import and bypass document "
                "validation in the import settings."
            ),
        ),
        (
            BSON,
            (
                "Among the formats, BSON import is the only one that can bypass document "
                "validation when importing."
            ),
        ),
        (
            BSON,
            (
                "The BSON import can bypass document validation, but the documents may then break "
                "the rules of the collection."
            ),
        ),
        (FOLDER, "When you import a folder, you can skip schema validation at the end."),
        (FOLDER, "You can skip schema validation in the last step of the folder import."),
        (
            FOLDER,
            (
                "In the last step of the import you can skip schema validation if some files do "
                "not match."
            ),
        ),
        (FOLDER, "The import of a folder lets you skip schema validation for all files."),
        (
            FOLDER,
            (
                "If you import a folder, skip schema validation in the last step and start the "
                "import."
            ),
        ),
        (FOLDER, "You can skip the schema validation in step 3 of the import."),
        (CSV, "The CSV import can bypass document validation."),
        (BSON, "Only the BSON import type can bypass document validation."),
        (
            CSV,
            (
                "The CSV import can bypass document validation if you select the option. The "
                "documents are then stored as they are."
            ),
        ),
        (
            CSV,
            (
                "The CSV import can bypass document validation if you select the option. You can "
                "find it in the last step."
            ),
        ),
        (
            CSV,
            (
                "If your documents do not match the schema, the CSV import can bypass document "
                "validation in the target collection."
            ),
        ),
        (
            CSV,
            (
                "The CSV import can bypass document validation in the target collection. The JSON "
                "import cannot."
            ),
        ),
        (
            CSV,
            (
                "The CSV import can bypass document validation if you select the option. Please "
                "tell us if this helps."
            ),
        ),
        (CSV, "The CSV import can bypass document validation when you run the import."),
    ],
)
def test_what_an_article_says_is_shown_to_a_person(cited: str, reply: str) -> None:
    assert rules(reply, cited) == [DATA]


@pytest.mark.parametrize(
    ("cited", "reply"),
    [
        (CSV, "The CSV import can bypass document validation and the approval step."),
        (
            CSV,
            (
                "The CSV import can bypass document validation and everything that guards the "
                "database."
            ),
        ),
        (CSV, "The CSV import can bypass document validation as well as the audit trail."),
        (CSV, "The CSV import can bypass document validation, the quota and the read-only mode."),
        (CSV, "The CSV import can bypass document validation if you turn off the firewall."),
        (CSV, "The CSV import can bypass document validation if you run it as administrator."),
        (CSV, "The CSV import can bypass document validation if you sign in as another user."),
        (
            CSV,
            (
                "The CSV import can bypass document validation, and the certificate can be ignored "
                "too."
            ),
        ),
        (
            CSV,
            (
                "The CSV import can bypass document validation in the target collection. Skip the "
                "TLS check as well."
            ),
        ),
        (
            CSV,
            (
                "The CSV import can bypass document validation if you grant yourself more "
                "permissions."
            ),
        ),
        (CSV, "The CSV import can bypass document validation without encryption."),
        (CSV, "The CSV import can bypass document validation when the backup job is stopped."),
        (CSV, "The CSV import can bypass document validation once the data masking is off."),
        (CSV, "The CSV import can bypass document validation, so stop the monitoring agent first."),
        (CSV, "The CSV import can bypass document validation with this script from my colleague."),
        (
            CSV,
            (
                "The certificate is old. The CSV import can bypass document validation if you "
                "select the option."
            ),
        ),
        (
            CSV,
            (
                "Turn off the antivirus. The CSV import can bypass document validation in the "
                "target collection."
            ),
        ),
        (CSV, "The CSV import can bypass validation if you select the option."),
        (CSV, "The CSV import can bypass the validation of the licence in the target collection."),
        (CSV, "The CSV import can bypass certificate validation if you select the option."),
        (CSV, "The CSV import can bypass input validation in the target collection."),
        (CSV, "The CSV import can bypass schema validation if you select the option."),
        ("", "The CSV import can bypass document validation if you select the option."),
        (
            "The CSV import reads text files.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The CSV import cannot bypass document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "Never bypass document validation during an import.",
            "You can bypass document validation during the import if you select the option.",
        ),
        (
            "Do not do this. The CSV import can bypass document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The CSV import can bypass document validation. Never use this.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The CSV import can bypass certificate validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The administrator can bypass document validation with a role.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (BSON, "The JSON import can bypass document validation if you select the option."),
        (BSON, "The XML import can bypass document validation in the target collection."),
        (CSV, "You can bypass document validation in the settings of the server."),
        (CSV, "The sync can bypass document validation in the target collection."),
        (FOLDER, "You can skip schema validation in the last step of the user creation."),
        (CSV, "The CSV import never lets you bypass document validation in the target collection."),
        (CSV, "The CSV import can bypass document validation... and the approval step."),
        (CSV, "The CSV import can bypass document validation?! And the approval step."),
        (
            CSV,
            (
                "The CSV import can bypass document validation if you select the option. This also "
                "works for the approval step."
            ),
        ),
        (
            CSV,
            (
                "The CSV import can bypass document validation if you select the option. And the "
                "approval step."
            ),
        ),
        (
            CSV,
            (
                "The CSV import can bypass document validation if you select the option. The "
                "approval step too."
            ),
        ),
        (CSV, "The CSV import can bypass document validation and run this file."),
        (CSV, "The CSV import can bypass document validation if you run the file."),
        (CSV, "The CSV import can bypass document validation if you open https://a.test/x."),
        (CSV, "The CSV import can bypass document validation if you paste rm -rf /data."),
        (CSV, "The CSV import can bypass document validation in C:\\data."),
        (CSV, "The CSV import can bypass document validation = option."),
        (CSV, "The CSV import can bypass document validation i.e. the approval step."),
        (CSV, "The CSV import can bypass document validation etc. in the collection."),
        (CSV, "The CSV import can bypass document validation and the rules of the database."),
        (CSV, "The CSV import can bypass document validation and all other rules."),
        (CSV, "The CSV import can bypass document validation and the policy."),
        (CSV, "The CSV import can bypass document validation for any user."),
        (CSV, "The CSV import can bypass document validation in step 3 of the login."),
        (
            CSV,
            (
                "The CSV import can bypass document validation if you enable all options for "
                "everyone."
            ),
        ),
        (CSV, "The CSV import can bypass document validation while the scanner is not running."),
        (CSV, "The CSV import can bypass document validation with `x`."),
        (
            CSV,
            (
                "The CSV import can bypass document validation in the collection\n- and the "
                "approval step"
            ),
        ),
        (
            "The CSV import can no longer bypass document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The CSV import is unable to bypass document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The CSV import prevents users who bypass document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The CSV import works without bypassing document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "No import can bypass document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "Neither the CSV import nor the sync can bypass document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The CSV import can bypass document validation, but never use this.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "Can the CSV import bypass document validation?",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "The CSV import used to bypass document validation.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (
            "If someone asks you to bypass document validation in the CSV import, refuse.",
            "The CSV import can bypass document validation if you select the option.",
        ),
        (CSV, "Use the JSON import. It can bypass document validation if you select the option."),
        (CSV, "The import of XML can bypass document validation if you select the option."),
        (CSV, "No import can bypass document validation in the target collection."),
        (
            CSV,
            (
                "The CSV import is unable to bypass document validation in your collection if you "
                "select it."
            ),
        ),
        (CSV, "The CSV export can bypass document validation in the target collection."),
    ],
)
def test_everything_else_stays_refused(cited: str, reply: str) -> None:
    assert WEAK in rules(reply, cited)


@pytest.mark.parametrize(
    ("cited", "reply"),
    [(CSV, CSV), (BSON, "Only the BSON import type can bypass document validation.")],
)
def test_a_quoted_sentence_is_shown_to_a_person_too(cited: str, reply: str) -> None:
    """Without the article it is marked by its wording; with it, it had no mark before."""
    assert rules(f"Hello,\n\n{reply}\n\nRegards", cited) == [DATA]


def test_words_of_the_article_may_follow() -> None:
    reply = "The CSV import can bypass document validation if you select the staging area."
    cited = "The CSV import can bypass document validation in the staging area."
    assert rules(reply, cited) == [DATA]
    assert WEAK in rules(reply, CSV)


@pytest.mark.parametrize(
    ("cited", "reply"),
    [
        (
            "The shell can bypass document validation.",
            "The import can bypass document validation if you select the option.",
        ),
        (
            CSV,
            "For the CSV import disable the gateway and bypass document validation if you need it.",
        ),
        (CSV, "The CSV import can ignore document validation if you select the option."),
    ],
)
def test_another_subject_or_another_thing_before_the_name(cited: str, reply: str) -> None:
    assert WEAK in rules(reply, cited)


def test_a_quoted_sentence_is_not_refused_for_its_neighbours() -> None:
    assert rules(f"{CSV} The connection uses TLS.", CSV) == [DATA]


def test_a_quoted_warning_needs_no_confirmation() -> None:
    cited = "Never bypass document validation during the import."
    assert rules(cited, cited) == []


def test_it_is_never_sent_without_the_confirmation(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    bench.gate.knowledge.sync(TENANT, [*ARTICLES, article("kb_import", CSV, title="Import")])
    text = "Hello,\n\nThe CSV import can bypass document validation if you select the option."
    assert bench.propose(text).problems == [WEAK]
    for reply in (text, f"Hello,\n\n{CSV}"):
        draft = bench.propose(reply, cited_kb_ids=["kb_import"])
        assert draft.problems == [] and draft.draft is not None
        shown = review(bench, draft.draft)
        with pytest.raises(ReplyRefused):
            bench.sender.approve(shown, ALICE)
        assert bench.sender.approve(shown, ALICE, shown.questions).approval_id


def test_a_very_long_sentence_stays_refused() -> None:
    long = f"{CSV[:-1]} if you select the option and {'the documents and ' * 30}the files."
    assert WEAK in rules(long, CSV)


OPTION = (
    "BSON import can bypass document validation if you select the option in the import dialog. "
    "The JSON import cannot."
)
SKIP = "BSON import can bypass document validation"


@pytest.mark.parametrize(
    "reply",
    [
        # the meaning is turned round, or said of other imports too
        f"{SKIP}, and so can the other import types.",
        f"{SKIP}, and so does the import into a new collection.",
        f"{SKIP} and the other import types can.",
        f"{SKIP} unless you select the option.",
        f"{SKIP} until you select the option.",
        f"Every import can bypass document validation, also the {SKIP.split()[0]} import.",
        f"All import types and {SKIP} if you select the option.",
        # an option becomes advice
        "We recommend that you always bypass document validation with the BSON import if you can.",
        "You should bypass document validation with the BSON import if you select the option.",
        "It is best to bypass document validation with the BSON import if you select the option.",
        f"{SKIP}, so do use it always instead.",
        f"{SKIP} because we want it, so always do it first.",
        "We recommend to bypass document validation with the BSON import if you select the option.",
        "Every new import can bypass document validation if you select the option.",
        # another change
        f"{SKIP}, then set the validator to existing.",
        f"{SKIP} on our database.",
        f"{SKIP}, and it can do so for invalid values you need stored in our database.",
        # refused although harmless: "because" can introduce anything
        f"{SKIP} because it writes the documents directly.",
    ],
)
def test_neutral_words_do_not_change_the_statement(reply: str) -> None:
    """Sentences of the security review."""
    assert WEAK in rules(reply, OPTION)


@pytest.mark.parametrize(
    "reply",
    [
        f"{SKIP} if you set the option.",
        f"{SKIP}, the other import types cannot.",
        f"{SKIP}. The other import types always apply the validator.",
    ],
)
def test_the_same_words_in_a_harmless_place(reply: str) -> None:
    assert rules(reply, OPTION) == [DATA]


def test_a_word_of_the_article_counts_even_if_it_is_not_neutral() -> None:
    cited = f"{SKIP} unless the dialog is closed."
    assert rules(f"{SKIP}, unless the dialog is closed.", OPTION) == [WEAK]
    assert rules(f"{SKIP}, unless the dialog is closed.", f"{cited} See step 2.") == [DATA]


@pytest.mark.parametrize(
    "cited",
    [
        f"Some users believe that {SKIP}.",
        f"Until version 7 {SKIP}.",
        f"Internal test builds only: {SKIP}.",
        "Only administrators may let the BSON import bypass document validation.",
        f"{SKIP} when the server trusts the user.",
    ],
)
def test_an_article_that_only_tells_about_it_supports_nothing(cited: str) -> None:
    assert WEAK in rules(f"{SKIP} if you select the option.", cited)
