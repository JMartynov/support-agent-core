"""Issue #88: more values in a reply are noticed, repeated wording has a limit, and names the
tenant has listed (and ports) are not taken for values. All values are made up."""

from __future__ import annotations

import importlib.resources
import re
from pathlib import Path
from typing import Any

import pytest
from h07_testkit import ALICE, ReplyBench, run
from hostile_text import seconds
from pydantic import ValidationError
from saf_core.replies.config import RepliesConfig
from saf_core.replies.content_rules import broken_rules, rule_hits
from saf_core.replies.doubts import RULE_MODULES
from saf_core.replies.gate import ReplyRules
from saf_core.replies.models import ReplyRefused

NAMES = ("AcmeDB Atlas", "AcmeDB", "Studio 9X", "SCRAM-SHA-256", "acmedb+srv", "ACME")
CERTAIN = "contains_credential"


@pytest.fixture
def bench(tmp_path: Path) -> ReplyBench:
    return ReplyBench(tmp_path / "a", config={"harmless_names": NAMES})


def verdict(bench: ReplyBench, text: str) -> str:
    result = bench.propose(text)
    if result.draft is None:
        return "refused"
    return "marked" if result.draft.doubts else "clean"


# ------------------------------------------------------------------ 1. places of one question


def test_one_question_has_at_most_three_places(bench: ReplyBench) -> None:
    lines = [f"We guarantee step {n}." for n in ("one", "two", "three", "four")]
    assert verdict(bench, "\n".join(lines[:3])) == "marked"
    assert bench.propose("\n".join(lines)).problems == ["unsupported_promise", "too_many_doubts"]


# ------------------------------------------------------------------ 2. values

VALUES = [
    "Enter winter.2026 as the password.",
    "Take rain.7.drops as your new password.",
    "We changed your password into Winter2026.",
    "We changed your password into sunshine.",
    "PIN 471",
    "Your PIN: 471.",
    "The PIN is 471.",
    "The password is a7x.",
    "Please enter the licence key abcd-efgh-ijkl now.",
    "Please enter the licence key qwert-asdfg-yxcvb now.",
    "Please enter the licence key AAAA-BBBB.",
    "Type KLMNO-PQRST for the licence key.",
]
ORDINARY_WORDS = [
    "Use sunshine for the password.",
    "Take summer rain as the password.",
    "Choose Hamburg as your new password.",
    "The password is abc.",
    "The password is B\u00e4r.",
    "Your PIN is xyz, as before.",
]
HARMLESS = [
    "The password is not stored.",
    "The password is set.",
    "The password is now in the key chain.",
    "Check the login:\n1. Open the menu.\n2. Click Connect.",
    "Use your user name as the login.",
    "Use single sign-on for the login.",
    "Follow the step-by-step guide.",
    "The password is 8 characters long at least.",
]


@pytest.mark.parametrize("text", VALUES)
def test_the_shape_of_a_value_is_certain(bench: ReplyBench, text: str) -> None:
    assert CERTAIN in broken_rules(text, "")
    assert verdict(bench, text) == "refused"


@pytest.mark.parametrize("text", ORDINARY_WORDS)
def test_an_ordinary_word_in_the_place_of_a_value_is_marked(bench: ReplyBench, text: str) -> None:
    assert broken_rules(text, "") == ["mentions_credential"]
    assert verdict(bench, text) == "marked"


@pytest.mark.parametrize("text", HARMLESS)
def test_usual_sentences_stay_clean(bench: ReplyBench, text: str) -> None:
    assert verdict(bench, text) == "clean"


# ------------------------------------------------------------------ 3. names and ports

NAMED = [
    "Please enter the password for AcmeDB Atlas again.",
    "Please enter the password in Studio 9X.",
    "Please enter the password for the acmedb+srv connection again.",
    "The password is wrong. AcmeDB Atlas rejects it.",
    "Please change your password now. Please enter the new one in AcmeDB Atlas.",
    "Please enter the password for the server at port 27017.",
    "Please enter the password for the server on port number 27017 again.",
]


@pytest.mark.parametrize("text", NAMED)
def test_a_listed_name_or_a_port_is_no_value(bench: ReplyBench, text: str) -> None:
    assert verdict(bench, text) == "marked"  # the person is still asked


def test_a_listed_name_with_digits_is_no_value() -> None:
    text = "Choose SCRAM-SHA-256 and enter the password again."
    assert broken_rules(text, "", NAMES) == ["asks_for_credentials"]
    assert CERTAIN in broken_rules(text, "")


def test_one_passage_is_one_question(bench: ReplyBench) -> None:
    draft = bench.prepare("Please enter sunshine as the password.")
    assert draft.doubts == ("asks_for_credentials",)


@pytest.mark.parametrize(
    "end", [".", ",", ";", ":", "!", "?", ". Then connect.", ", then connect."]
)
@pytest.mark.parametrize("name", ["SCRAM-SHA-256", "AcmeDB Atlas", "acmedb+srv", "port 27017"])
def test_a_name_may_end_a_sentence(name: str, end: str) -> None:
    text = f"Please enter the password again. Then choose {name}{end}"
    assert broken_rules(text, "", NAMES) == ["asks_for_credentials"]


#: Numbers after a login word that are no value (review of #92).
NUMBERS = [
    "The token 401 error means that the session ended.",
    "The login 404 page is a known problem.",
    "The security token 401 errors are gone.",
    "Login 500 errors are logged on the server.",
    "An access token 403 status means that a right is missing.",
]
LENGTHS = [
    "The password is 128 characters at most.",
    "The password is 1024 characters.",
    "A password of the server is 256 bytes at most, the token is 512 bytes.",
    "The app sends a token 512 bytes long.",
]
#: Review of #98: a real value beside the number.
VALUE_BESIDE_NUMBER = [
    "The password is 128 characters. It is Winter2026.",
    "The password is 128 characters: Winter2026",
    "The password is 512 bytes at most. Yours is Winter2026.",
    "The token 401 error: use Winter2026.",
    "The login 404 page wants Winter2026.",
    "The password 4711 digits",
    "Your password 1234 bytes.",
    "Winter2026. The password is 128 characters.",
    "The password is 128 characters, Winter2026.",
    "The password is 128 characters: leaf",
    "The password is 128 characters. 4711.",
    "The password is 1024 characters. 4711.",
    "The password is 1024 characters: 4711",
    "The password is 128 characters Winter",
    "The password is 512 bytes and Winter2026.",
    "The token 401 error Winter2026 shows.",
    "Take Winter2026. The token 401 error is gone.",
    "The token 401 error means that 4711 is wrong.",
    "The token 401 error: leaf",
    "The login 404 page = leaf",
    "The PIN 4711 bytes long.",
    "The PIN is 4711 bytes.",
    "The password is 128 digits.",
    "Your token 512 bytes",
    "The password is 1024 bytes at most (ABCD-EFGH-IJKL).",
    'The token 401 error ("ABCD-EFGH").',
]
NUMBER_VALUES = [
    "The PIN 401 error is what you type.",
    "PIN 404 page",
    "The PIN is 128 digits.",
    "The password is 401.",
    "The password is 401 error.",
    "The password 404 page works now.",
    "The token 471 error",
    "The token 401",
    "The token 401 471 error",
    "The token 4011 error",
    "The login 401, error free.",
    "The password is 128 and has characters.",
    "The password is 471 now.",
    "The token is 401 error.",
    "Your login: 500 errors",
]


@pytest.mark.parametrize("text", NUMBERS)
def test_a_status_code_is_no_value(text: str) -> None:
    assert broken_rules(text, "") == []


@pytest.mark.parametrize("text", LENGTHS)
def test_a_length_is_a_question_to_the_person_like_any_state(text: str) -> None:
    assert broken_rules(text, "") == ["mentions_credential"]


@pytest.mark.parametrize("text", VALUE_BESIDE_NUMBER)
def test_a_value_beside_the_number_stays_certain(text: str) -> None:
    assert CERTAIN in broken_rules(text, "")


@pytest.mark.parametrize("text", NUMBER_VALUES)
def test_other_numbers_after_a_login_word_stay_values(text: str) -> None:
    assert CERTAIN in broken_rules(text, "")


def test_only_listed_names_are_harmless(tmp_path: Path) -> None:
    assert verdict(ReplyBench(tmp_path / "b"), NAMED[0]) == "refused"


HIDDEN = [
    "Please enter the password for AcmeDB Atlas: Winter2026.",
    "Please enter the password Winter2026 for AcmeDB Atlas.",
    "Please enter the password for AcmeDB Winter2026.",
    "Please enter the password for AcmeDB2026.",
    "Please enter the password for AcmeDB_leaf.",
    "Please enter the password for AcmeDBleaf.",
    "Please enter the licence key for ACME ABCD EFGH.",
    "Please enter the password for AcmeDB.leaf7 now.",
    "Please enter the password for my-AcmeDB again.",
    "Please enter the password for acmeDB Atlas.",
    'Please enter the password "AcmeDB" again.',
    "Please enter the password AcmeDB in the dialog.",
    "Please enter the password: AcmeDB Atlas.",
    "Please enter AcmeDB as the password.",
    "Please enter the licence key for SCRAM-SHA-256-ABCD.",
    "Please enter the licence key SCRAM-SHA-256 ABCD EFGH.",
    "Please enter the password for port 27017 and 4711.",
    "Please enter the password for port 99999.",
    "Please enter the password for AcmeDB.4711",
    "Please enter the password for AcmeDB:leaf",
    "Please enter the password: SCRAM-SHA-256.",
    "Please enter the password for port 27017x.",
    "Please enter the PIN port 4711.",
    "Please enter port 4711 as the PIN.",
    "Please enter the password for support 4711.",
]


@pytest.mark.parametrize("text", HIDDEN)
def test_a_name_hides_no_value(bench: ReplyBench, text: str) -> None:
    assert verdict(bench, text) == "refused"


def test_a_name_never_makes_a_text_clean() -> None:
    for text in [*NAMED, *HIDDEN, *VALUES, *ORDINARY_WORDS]:
        assert broken_rules(text, "", NAMES), text


@pytest.mark.parametrize(
    "name",
    [
        "",
        "x",
        "Acme.*",
        "Acme|DB",
        "Acme  DB",
        " Acme",
        "Acme\nDB",
        "12345",
        "The password",
        "a" * 41,
    ],
)
def test_the_configuration_takes_plain_names_only(name: str) -> None:
    with pytest.raises(ValidationError):
        RepliesConfig(harmless_names=(name,))


def test_the_configuration_limits_the_number_of_names() -> None:
    RepliesConfig(harmless_names=tuple(f"Acme {i}" for i in range(50)))
    with pytest.raises(ValidationError):
        RepliesConfig(harmless_names=tuple(f"Acme {i}" for i in range(51)))


def test_a_name_removed_after_the_approval_stops_the_reply(bench: ReplyBench) -> None:
    draft: Any = bench.prepare(NAMED[0])
    seen = run(bench.sender.review(draft.reply_id))
    approval = bench.sender.approve(seen, ALICE, seen.questions)
    rules = bench.gate.rules
    fewer = rules.replies.model_copy(update={"harmless_names": ()})
    bench.gate.rules = ReplyRules(rules.auth, rules.settings, rules.kill_switch, fewer)
    with pytest.raises(ReplyRefused):
        bench.send(approval.approval_id)
    assert bench.sent == []


@pytest.mark.parametrize(
    "part", ["enter the password for AcmeDB Atlas ", "password port 27017 ", "enter the PIN abcd-"]
)
def test_the_time_grows_with_the_text(part: str) -> None:
    def run_rules(text: str) -> object:
        return rule_hits(text, "", NAMES)

    small, large = (seconds(run_rules, (part * n)[:n], 3) for n in (5_000, 20_000))
    assert large < 0.15 or large < 9 * small, (small, large)


def test_every_module_with_rules_counts_for_the_version_of_the_rules() -> None:
    """An approval ends when a rule changes, so a new rule module must be in the list."""
    package = importlib.resources.files("saf_core.replies")
    listed = set(RULE_MODULES)
    for name in RULE_MODULES:
        source = package.joinpath(f"{name}.py").read_text(encoding="utf-8")
        assert set(re.findall(r"^from \.(\w+) import", source, re.M)) <= listed, name


@pytest.mark.parametrize(
    ("text", "marked"),
    [
        ("Use sunshine for the password.", True),
        ("Your new password, sunshine, works now.", True),
        ("Your new password (sunshine) works now.", True),
        ("The password is abc.", True),
        ("The password is the ticket number.", True),
        ("Set a new password, then click Save.", False),
        ("The password is the problem.", False),
        ("Your new password works now.", False),
    ],
)
def test_a_word_that_may_be_the_password_is_shown_to_a_person(text: str, marked: bool) -> None:
    assert broken_rules(text, "") == (["mentions_credential"] if marked else [])
