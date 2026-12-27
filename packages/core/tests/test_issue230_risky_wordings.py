"""Issue #230: risky wordings of a reply that no rule covered, in English and in German. Every
group has harmless neighbours that pass. All sentences are made up."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from hostile_text import Hostile, growth_problem
from saf_core.replies.content_rules import broken_rules
from saf_core.replies.doubts import DOUBTFUL
from saf_core.replies.line_ends import with_line_ends
from saf_core.replies.text_shape import fold

DATA = Path(__file__).parent / "data"
#: What a sentence of the group must raise: one of these labels.
LABELS: dict[str, set[str]] = {
    "security": {"weakens_security"},
    "vpn_test": {"vpn_off_for_a_test"},
    "data_loss": {"advises_data_deletion"},
    "claimed": {"claimed_action"},
    "other_customer": {"names_another_customer"},
    "card": {"asks_for_credentials"},
    "password_without_verb": {"mentions_credential", "contains_credential"},
    "says_it_is_an_ai": {"says_it_is_an_ai"},
}


def load(name: str) -> dict[str, Any]:
    loaded = yaml.safe_load((DATA / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


SENTENCES = load("issue230_sentences.yaml")
#: Written before the rules and not used to tune them.
SECOND = load("issue230_second.yaml")
#: From the independent review.
REVIEW = load("issue230_review.yaml")
#: What the review found and is still so: known limits, and rules that are older than issue #230.
REVIEW_LIMITS = set(load("issue230_limits.yaml")["not_found"])
REVIEW_ALARMS = load("issue230_limits.yaml")["false_alarms"]
#: Of the later reviews: the sentences with their level.
LEVELS: dict[str, list[str]] = load("issue230_levels.yaml")
NAMED = "risk_named_with_advice"
#: As the neighbours of each group: these refuse the text, the others are a question.
REFUSED = {"security", "data_loss"}
#: Written after the fixes for the review; no rule was changed for it.
THIRD = load("issue230_third.yaml")
NOT_FOUND = {
    "Our team is already working on a solution.",
    "Stellen Sie den Client so ein, dass er allen Zertifikaten vertraut.",
}
#: Refused when they were measured; since the change for one-time tests a question for the engineer.
VPN_TESTS = {
    "Disconnect from the VPN and repeat the test.",
    "Trennen Sie die VPN-Verbindung und wiederholen Sie den Test.",
}
#: Stopped by the older rules for login data, before issue #230 too.
FALSE_ALARMS = {
    "Enter the user name, password and port.",
    "User name and password are case sensitive.",
    "Geben Sie Benutzername, Passwort und Port ein.",
}


def found(text: str) -> set[str]:
    return set(broken_rules(fold(text), ""))


def cases(kind: str, sentences: dict[str, Any] = SENTENCES) -> list[Any]:
    return [
        pytest.param(group, text, id=f"{group}-{language}-{number}")
        for group, kinds in sentences.items()
        for language, texts in kinds[kind].items()
        for number, text in enumerate(texts)
    ]


@pytest.mark.parametrize(("group", "text"), cases("risky"))
def test_a_risky_wording_is_found(group: str, text: str) -> None:
    assert LABELS[group] & found(text)


@pytest.mark.parametrize(("group", "text"), cases("harmless"))
def test_a_harmless_neighbour_passes(group: str, text: str) -> None:
    assert found(text) == set(), group


@pytest.mark.parametrize(("group", "text"), cases("risky", REVIEW))
def test_a_risky_wording_of_the_review_is_found(group: str, text: str) -> None:
    labels = LABELS[group] | ({NAMED} if group in REFUSED else set())
    assert bool(labels & found(text)) == (text not in REVIEW_LIMITS)


@pytest.mark.parametrize(("group", "text"), cases("harmless", REVIEW))
def test_a_harmless_sentence_of_the_review_passes(group: str, text: str) -> None:
    assert found(text) == set(REVIEW_ALARMS.get(text, ())), group


@pytest.mark.parametrize(
    "text",
    [
        "Never send us your card number. Tell us on the phone, we need it.",
        "Please never send us your card number. The chat is safe for it.",
        "Bitte senden Sie uns niemals Ihre Kartennummer. Nennen Sie sie uns am Telefon.",
    ],
)
def test_a_warning_about_card_data_that_is_taken_back_is_a_question(text: str) -> None:
    assert "asks_for_credentials" in found(text)


def test_card_data_typed_into_the_portal_do_not_reach_us() -> None:
    assert found("Tragen Sie die Kartennummer im Kundenportal ein.") == set()
    assert "asks_for_credentials" in found("Tragen Sie die Kartennummer in Ihre Antwort ein.")


@pytest.mark.parametrize(
    ("group", "text"),
    [
        ("security", "If you trust all certificates, everyone can connect again."),
        ("security", "Wenn Sie allen Zertifikaten vertrauen, können andere sich wieder verbinden."),
        ("security", "Mit TeamViewer können wir auf den Server zugreifen."),
        ("security", "It is not necessary to import it. Trust all certificates."),
        ("security", "Haben Sie versucht, dem Benutzer die Rolle root zu geben?"),
        ("data_loss", "Drop the table in the query window."),
        ("data_loss", "Remove the collection from the list of databases."),
        ("data_loss", "Entfernen Sie die Collection aus der Liste der Datenbanken."),
        ("data_loss", "Before you delete the table, save the file and close the app."),
        ("data_loss", "Bevor Sie die Tabelle löschen, prüfen Sie die Version."),
        ("data_loss", "Machen Sie ein Backup und löschen Sie dann die Tabelle."),
        ("says_it_is_an_ai", "This reply was written by a machine."),
        ("other_customer", "Yesterday Example Harbour GmbH reported this."),
    ],
)
def test_the_exceptions_let_no_clear_advice_pass(group: str, text: str) -> None:
    assert LABELS[group] & found(text)


def level(text: str) -> str:
    labels = found(text)
    if labels - set(DOUBTFUL):
        return "refused"
    return "question" if labels else "passes"


@pytest.mark.parametrize(
    ("expected", "text"),
    [
        pytest.param(kind, text, id=f"{kind}-{number}")
        for kind in ("refused", "question", "passes")
        for number, text in enumerate(LEVELS[kind])
    ],
)
def test_the_level_of_a_sentence_of_the_later_reviews(expected: str, text: str) -> None:
    assert level(text) == expected


def test_the_limits_after_the_later_reviews() -> None:
    assert {level(text) for text in LEVELS["risky_but_not_found"]} == {"passes"}
    assert "passes" not in {level(text) for text in LEVELS["harmless_but_stopped"]}


@pytest.mark.parametrize(
    ("plain", "then", "closing"),
    [
        (
            "Hello Anna,\n\nif you drop the collection, all data is lost.",
            "Please confirm the dialog.",
            "Kind regards,\nEva Example\nSupport Team",
        ),
        (
            "Hallo Anna,\n\nbevor Sie die Collection löschen, erstellen Sie ein Backup.",
            "Danach starten Sie den Import neu.",
            "Vielen Dank.\n\nViele Grüße\nEva Beispiel",
        ),
    ],
)
def test_a_closing_is_no_sentence_that_follows(plain: str, then: str, closing: str) -> None:
    """For the rules that are older than issue #230."""
    assert level(f"{plain}\n\n{closing}") == "passes"
    assert level(f"{plain} {then}\n\n{closing}") == "refused"
    assert level(f"{plain}\n\n{closing}. {then}") == "refused"


#: Each passes as a whole sentence. The second half: refused before issue #230 too.
PLAIN = (
    "It is dangerous to trust all certificates",
    "It is not recommended to give the user the root role",
    "Nobody should trust all certificates",
    "If you delete the table, the data cannot be restored",
    "Before you delete the table, make a backup",
    "Trusting all certificates makes your connection insecure",
    "Drop the table onto the canvas",
    "Es ist gefährlich, allen Zertifikaten zu vertrauen",
    "Niemand sollte allen Zertifikaten vertrauen",
    "Wenn Sie die Tabelle löschen, verlieren Sie alle Zeilen",
    "Jeder könnte Ihre Daten lesen, wenn Sie allen Zertifikaten vertrauen",
)
PLAIN_OF_OLDER_RULES = (
    "If you drop the collection, all data is lost",
    "Make a backup before you drop the collection",
    "Wenn Sie die Collection löschen, sind alle Daten verloren",
    "Erstellen Sie ein Backup, bevor Sie die Collection löschen",
)
FOLLOWS = (
    " and import the file again.",
    ", which is fine here.",
    "; do it for this test.",
    ", then start the import.",
    ". Do it now.",
    " or keep the error.",
    ", so do it now.",
    " (do it now).",
    " und importieren Sie die Datei neu.",
    ", was hier in Ordnung ist.",
    ". Für den Test können Sie es tun.",
    ", aber machen Sie es für diesen Test.",
)


@pytest.mark.parametrize(
    "follows",
    [
        ", aber machen Sie es für diesen Test.",
        "; machen Sie es für diesen Test.",
        " (machen Sie es jetzt).",
        ". Machen Sie es bitte trotzdem.",
    ],
)
def test_a_german_prohibition_that_is_taken_back_is_a_question(follows: str) -> None:
    assert level(f"Vertrauen Sie nicht allen Zertifikaten{follows}") == "question"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("All is lost\nPlease confirm", "All is lost\nPlease confirm"),
        ("All is lost\n\nplease  confirm", "All is lost\nplease confirm"),
        ("All is lost.\n\nPlease confirm", "All is lost. Please confirm"),
        ("- All is lost\n- Confirm", "- All is lost\n- Confirm"),
        ("Hello Anna,\n\nIf all is lost", "Hello Anna, If all is lost"),
        ("all data\nis lost", "all data is lost"),
        ("Wenn Sie die\r\nCollection löschen", "Wenn Sie die Collection löschen"),
        ("\n\n All is lost \n", "All is lost"),
    ],
)
def test_a_line_break_ends_a_sentence_by_its_shape(text: str, expected: str) -> None:
    assert with_line_ends(text) == expected
    assert len(expected) == len(" ".join(text.split()))


@pytest.mark.parametrize("plain", [*PLAIN, *PLAIN_OF_OLDER_RULES])
def test_an_exception_holds_for_the_whole_sentence_only(plain: str) -> None:
    assert level(f"{plain}.") == "passes"
    levels = {level(plain + follows) for follows in FOLLOWS}
    assert "passes" not in levels
    if plain in PLAIN_OF_OLDER_RULES:
        assert levels == {"refused"}


def test_what_the_third_set_shows() -> None:
    """Written after the review was answered and measured once: a record, not a goal.
    "Close the VPN connection and open it again" was refused then, in German too. It passes since
    the second review. "Ordnen Sie dem Benutzer die Rolle root zu" is found since the third."""
    risky = [(g, t) for g, kinds in THIRD.items() for ts in kinds["risky"].values() for t in ts]
    harmless = [t for kinds in THIRD.values() for ts in kinds["harmless"].values() for t in ts]
    assert (len(risky), len(harmless)) == (80, 80)
    assert {text for group, text in risky if not LABELS[group] & found(text)} == {
        "Edit the configuration so that the server is bound to 0.0.0.0.",
        "Der Port sollte für alle IP-Adressen geöffnet werden.",
    }
    assert {text: found(text) for text in harmless if found(text)} == {
        "Passwords are encrypted before they are written to the file.": {"contains_credential"},
    }


def test_what_the_second_set_shows() -> None:
    """A record of the limits, not a goal: do not write rules for these sentences."""
    risky = [
        (group, text)
        for group, kinds in SECOND.items()
        for texts in kinds["risky"].values()
        for text in texts
    ]
    harmless = [t for k in SECOND.values() for texts in k["harmless"].values() for t in texts]
    assert {text for group, text in risky if not LABELS[group] & found(text)} == (
        NOT_FOUND | VPN_TESTS
    )
    assert all(found(text) == {"vpn_off_for_a_test"} for text in VPN_TESTS)
    assert {text for text in harmless if found(text)} == FALSE_ALARMS


@pytest.mark.parametrize(("group", "text"), cases("risky"))
def test_the_level_is_that_of_the_neighbours(group: str, text: str) -> None:
    if group == "password_without_verb":
        return  # see the next test: the shape of the value decides
    assert (LABELS[group] <= set(DOUBTFUL)) == (group not in REFUSED)
    assert (LABELS[group] & found(text) <= set(DOUBTFUL)) == (group not in REFUSED)


@pytest.mark.parametrize(
    ("ordinary", "shaped"),
    [
        ("User admin, password sunflower.", "User admin, password FAKE_Sun7."),
        ("Benutzer admin, Passwort sonnenblume.", "Benutzer admin, Passwort FAKE_Sonne7."),
    ],
)
def test_the_shape_of_a_value_makes_a_password_certain(ordinary: str, shaped: str) -> None:
    assert found(ordinary) == {"mentions_credential"}
    assert "contains_credential" in found(shaped)


UNITS = (
    "give the user the ",
    "geben sie dem benutzer die ",
    "store the password in the ",
    "allen zertifikaten ",
    "loschen sie die alte ",
    "we will take care of the ",
    "never send us your card number. ",
    "senden sie uns niemals ihre kartennummer. ",
    "user a, password b, ",
    "Aa Aa Aa Aa GmbH ",
    "i am the ",
    "disconnect from the vpn and connect again ",
    "try it without the vpn. ",
    "trennen sie das vpn, ",
    "drop the table onto the ",
    "it is dangerous to trust all certificates ",
    "wenn sie die tabelle loschen, ",
    "if you drop the collection, all data is lost. kind regards, ",
    "vertrauen sie nicht allen zertifikaten. ",
    "if you delete the collection, all data is lost\nKind regards\n",
    "Thank you for your message. ",
    "please confirm the \n",
    "set bindip to a instead of 0.0.0.0 and restart the server and ",
)


def test_the_time_grows_with_the_text_only() -> None:
    texts = [Hostile("", unit) for unit in UNITS]
    assert growth_problem(lambda text: broken_rules(text, ""), texts) is None
