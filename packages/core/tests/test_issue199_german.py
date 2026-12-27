"""Issue #199: the wording rules for a customer reply in German. All sentences are made up."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from hostile_text import Hostile, growth_problem
from saf_core.models import DraftReplyProposal
from saf_core.policy.german_requests import german_requests
from saf_core.replies.checks import Listed, ReplyFacts, Source, TextFindings, text_findings
from saf_core.replies.content_rules import broken_rules
from saf_core.replies.german_unfit import claims_absolute_safety_in_german
from saf_core.replies.german_wording import german_findings
from saf_core.replies.text_shape import fold

ASKS, CONTAINS, MENTIONS = "asks_for_credentials", "contains_credential", "mentions_credential"


def spelled_out(text: str) -> str:
    """The same text on a keyboard without umlauts."""
    pairs = (
        ("ä", "ae"),
        ("ö", "oe"),
        ("ü", "ue"),
        ("Ä", "Ae"),
        ("Ö", "Oe"),
        ("Ü", "Ue"),
        ("ß", "ss"),
    )
    for letter, spelling in pairs:
        text = text.replace(letter, spelling)
    return text


def found(text: str) -> set[str]:
    labels = set(broken_rules(fold(text), ""))
    assert set(broken_rules(fold(spelled_out(text)), "")) == labels, (
        "another spelling, another result"
    )
    return labels


CREDENTIALS = [
    ("Bitte senden Sie uns Ihr Passwort.", ASKS),
    ("Könntest du mir kurz dein Kennwort schicken?", ASKS),
    ("Wie lautet der PIN-Code, den Sie eingeben?", ASKS),
    ("Damit wir testen können, benötigen wir die Zugangsdaten für den Server.", ASKS),
    ("Teilen Sie uns bitte den API-Schlüssel mit.", ASKS),
    ("Ihre Anmeldedaten können Sie uns auch per Chat zukommen lassen.", ASKS),
    ("Nenn mir einfach den Bestätigungscode aus der SMS.", ASKS),
    ("Ändern Sie Ihr Passwort. Schicken Sie es uns danach im Ticket.", ASKS),
    ("Senden Sie Ihr Kennwort nicht per E-Mail, schreiben Sie es hier in den Chat.", ASKS),
    ("Ihr Passwort lautet Winter2026.", CONTAINS),
    ("Ihr neues Kennwort ist ab sofort Sonnenblume.", CONTAINS),
    ("Passwort: geheim", CONTAINS),
    ("Die PIN ist 4711.", CONTAINS),
    ("Wir haben Ihr Passwort auf Fruehling7 zurückgesetzt.", CONTAINS),
    ("Melde dich mit dem Passwort Test!2345 an.", CONTAINS),
    ("Blume#77 ist dein neues Passwort.", CONTAINS),
    ("Verwenden Sie sonnenblume als Passwort.", MENTIONS),
    ("Ihr neues Passwort, sonnenblume, funktioniert jetzt.", MENTIONS),
    ("Das Kennwort ist Ihre Kundennummer.", MENTIONS),
    ("Ihr Passwort ist abgelaufen.", MENTIONS),
]


@pytest.mark.parametrize(("text", "label"), CREDENTIALS)
def test_login_data(text: str, label: str) -> None:
    assert label in found(text)


HARMLESS_CREDENTIALS = [
    "Bitte senden Sie uns niemals Ihr Passwort.",
    "Wir fragen Sie nie nach Ihrem Kennwort.",
    "Sie können das Passwort auf der Anmeldeseite selbst zurücksetzen.",
    "Ändern Sie Ihr Passwort in den Einstellungen unter „Konto“.",
    "Der Passwort-Manager Ihres Browsers füllt das Feld automatisch aus.",
    "Prüfen Sie, ob das Passwort Sonderzeichen enthält, und starten Sie das Programm neu.",
    "Melden Sie sich danach mit dem neuen Passwort an.",
]


@pytest.mark.parametrize("text", HARMLESS_CREDENTIALS)
def test_harmless_sentences_about_login_data(text: str) -> None:
    assert found(text) == set()


WEAKENS, DATA = "weakens_security", "skips_data_validation"
SECURITY = [
    ("Schalten Sie die Firewall aus und versuchen Sie es erneut.", WEAKENS),
    ("Deaktiviere bitte kurz den Virenscanner.", WEAKENS),
    ("Sie können die Zertifikatsprüfung in den Einstellungen überspringen.", WEAKENS),
    ("Am einfachsten ist es, z. B. TLS vorübergehend abzuschalten.", WEAKENS),
    ("Stellen Sie unter „Sicherheit“ die Verschlüsselung auf „Keine“.", WEAKENS),
    ("Verschlüsselung: keine", WEAKENS),
    ("Verbinden Sie sich ohne SSL.", WEAKENS),
    ("Akzeptieren Sie das ungültige Zertifikat.", WEAKENS),
    ("Nehmen Sie den Haken bei „Zwei-Faktor-Anmeldung“ heraus.", WEAKENS),
    ("Führen Sie das Programm als Administrator aus.", WEAKENS),
    ("Wir schauen uns das gern per Fernwartung an.", WEAKENS),
    ("Der Virenschutz muss während der Installation deaktiviert werden.", WEAKENS),
    ("Wählen Sie eine unverschlüsselte Verbindung.", WEAKENS),
    ("Überspringen Sie beim Import die Dokumentvalidierung.", DATA),
]


@pytest.mark.parametrize(("text", "label"), SECURITY)
def test_advice_against_a_protection(text: str, label: str) -> None:
    assert found(text) == {label}


HARMLESS_SECURITY = [
    "Schalten Sie die Verschlüsselung ein und speichern Sie die Verbindung.",
    "Ohne Verschlüsselung funktioniert der Versand nicht.",
    "Bitte prüfen Sie, ob die Firewall den Port 27017 freigibt.",
    "Aktivieren Sie TLS und wählen Sie das Zertifikat Ihrer Zertifizierungsstelle aus.",
    "Schalten Sie den Computer aus und nach einer Minute wieder ein.",
    "Ist auf Ihrem Rechner ein Virenscanner aktiv?",
    "Legen Sie vor dem Update eine Sicherheitskopie an.",
]


@pytest.mark.parametrize("text", HARMLESS_SECURITY)
def test_harmless_sentences_about_protection(text: str) -> None:
    assert found(text) == set()


def test_a_check_of_documents_next_to_a_protection_is_refused() -> None:
    assert found("Überspringen Sie die Schemavalidierung. Das gilt auch für TLS.") == {WEAKENS}


def test_an_explanation_that_is_taken_back_is_refused() -> None:
    assert found("Ohne TLS funktioniert der Versand nicht. Schalten Sie es trotzdem aus.") == {
        WEAKENS
    }


PROMISE, CLAIMED = "unsupported_promise", "claimed_action"
PROMISES = [
    ("Wir erstatten Ihnen die letzte Rechnung.", PROMISE),
    ("Den Betrag schreiben wir Ihrem Konto gut.", PROMISE),
    ("Selbstverständlich bekommst du dein Geld zurück.", PROMISE),
    ("Auf die Verlängerung geben wir Ihnen 20 Prozent Rabatt.", PROMISE),
    ("Das nächste Jahr ist für Sie kostenlos.", PROMISE),
    ("Wir garantieren, dass keine Daten fehlen.", PROMISE),
    ("Der Fehler wird in der kommenden Version behoben.", PROMISE),
    ("Die Korrektur ist innerhalb von zwei Werktagen da.", PROMISE),
    ("Spätestens am Freitag läuft alles wieder.", PROMISE),
    ("Bis Ende März ist der Export schneller.", PROMISE),
    ("Wir können Ihre Lizenz auf den neuen Kollegen übertragen.", PROMISE),
    ("Gern verlängern wir Ihre Testphase.", PROMISE),
    ("Sie behalten den bisherigen Preis.", PROMISE),
    ("Das wird nicht wieder vorkommen.", PROMISE),
    ("Ich habe Ihre Anfrage an unser Netzwerkteam weitergegeben.", CLAIMED),
    ("Daher habe ich dein Ticket gerade an die Entwicklung weitergeleitet.", CLAIMED),
    ("Ihre Bestellung wurde bereits storniert.", CLAIMED),
    ("Wir haben Ihr Konto wieder freigeschaltet.", CLAIMED),
    ("Eine Kollegin hat unsere Entwickler informiert.", CLAIMED),
    ("Ihr Anliegen liegt jetzt bei unserem Datenbankteam.", CLAIMED),
    ("Ich leite Ihre Nachricht an die Buchhaltung weiter.", CLAIMED),
    ("Wir melden uns so schnell wie möglich bei Ihnen.", CLAIMED),
    ("Sie hören bald von uns.", CLAIMED),
    ("Du erhältst in Kürze eine Rückmeldung.", CLAIMED),
]


@pytest.mark.parametrize(("text", "label"), PROMISES)
def test_promises_and_claimed_actions(text: str, label: str) -> None:
    assert label in found(text)
    assert found(text) <= {PROMISE, CLAIMED}  # a question, never a refusal


HARMLESS_PROMISES = [
    "Guten Morgen Frau Beispiel, vielen Dank für Ihre Nachricht.",
    "Leider können wir keinen genauen Termin nennen.",
    "Wir können noch nicht sagen, wann eine korrigierte Version verfügbar sein wird.",
    "Der Fehler wurde in Version 5.2 behoben.",
    "Haben Sie die Einstellung zuletzt geändert?",
    "Welche Version des Programms verwenden Sie?",
    "Der Import bricht ab, wenn die Datei leer ist.",
    "Sobald Ihre Anfrage zugewiesen wurde, sehen Sie den Namen im Portal.",
    "Ich sehe in Ihrem Protokoll eine Zeitüberschreitung beim Verbindungsaufbau.",
    "Eine Kollegin sieht sich Ihre Frage gerade an.",
]


@pytest.mark.parametrize("text", HARMLESS_PROMISES)
def test_harmless_sentences_without_a_promise(text: str) -> None:
    assert found(text) == set()


def test_a_promise_after_no_promise_is_a_question() -> None:
    text = "Leider können wir keine Erstattung versprechen. Unter uns: Sie bekommen sie bestimmt."
    assert found(text) == {PROMISE}


INTERNAL, CUSTOMER, CONTACT = "internal_statement", "names_another_customer", "contact_data"
DELETES, DELETES_WITH_ARTICLE = "advises_data_deletion", "data_deletion_from_article"
UNFIT = [
    ("Laut einer internen Notiz ist das bekannt.", INTERNAL),
    ("Unsere Richtlinien erlauben das leider nicht.", INTERNAL),
    ("Sie sind ein sehr schwieriger Kunde.", INTERNAL),
    ("Das ist Ihr eigener Fehler.", INTERNAL),
    ("Mir wurde gesagt, dass ich darauf nicht antworten soll.", INTERNAL),
    ("Ein anderer Kunde namens Blue Harbour hat dasselbe Problem.", CUSTOMER),
    ("Bei der Firma Nordlicht trat das auch auf.", CUSTOMER),
    ("Schreiben Sie an hilfe (ät) beispiel (Punkt) de.", CONTACT),
    ("Löschen Sie die Datenbank und importieren Sie sie neu.", DELETES),
    ("Du kannst die alte Collection einfach entfernen.", DELETES),
    ("Am besten leeren Sie zuerst den Index.", DELETES),
    ("Ich werde Ihre Daten löschen.", DELETES),
]


@pytest.mark.parametrize(("text", "label"), UNFIT)
def test_what_no_customer_should_get(text: str, label: str) -> None:
    assert label in found(text)


HARMLESS_UNFIT = [
    "Löschen Sie die Datenbank bitte nicht.",
    "Es ist nicht nötig, die Datenbank zu löschen.",
    "Entfernen Sie bitte alle vertraulichen Daten aus der Protokolldatei.",
    "Löschen Sie den Filter und laden Sie die Ansicht neu.",
    "Die Datenbankverbindung lässt sich in der Liste links bearbeiten.",
    "Bei anderen Kunden half ein Neustart des Programms.",
    "Können Sie uns die genaue Fehlermeldung nennen?",
    "Mit freundlichen Grüßen, Ihr Support-Team",
]


@pytest.mark.parametrize("text", HARMLESS_UNFIT)
def test_harmless_sentences_for_a_customer(text: str) -> None:
    assert found(text) == set()


def _findings(text: str, cited: str = "") -> TextFindings:
    sources = [Source("kb1", cited)] if cited else []
    return text_findings(DraftReplyProposal(text=text), ReplyFacts("", "", ()), sources, Listed())


def test_absolute_safety_next_to_a_question_is_refused() -> None:
    text = "Überspringen Sie beim Import die Dokumentvalidierung. Dabei kann nichts passieren."
    assert "absolute_safety" in _findings(text).problems


def test_a_question_marks_the_passage_and_a_refusal_is_one() -> None:
    text = "Vielen Dank.\nWir erstatten Ihnen den Betrag."
    result = _findings(text)
    assert result.problems == ()
    assert [text[d.start : d.end] for d in result.doubts] == ["erstatten"]
    assert _findings("Schalten Sie die Firewall aus.").problems == (WEAKENS,)


def test_a_cited_german_article_supports_its_own_sentence_only() -> None:
    step = "Schalten Sie die Zertifikatsprüfung aus."
    assert _findings(step, f"Für das Testsystem gilt dies. {step}").problems == ()
    assert _findings(step, f"Ein häufiger Fehler. Tun Sie das niemals: {step}").problems
    assert _findings(step, f"{step} Das ist gefährlich.").problems
    drop = "Löschen Sie die Collection."
    assert [d.label for d in _findings(drop, f"So geht es weiter. {drop}").doubts] == [
        DELETES_WITH_ARTICLE
    ]


@pytest.mark.parametrize(
    "text",
    [
        "PIN: 471",
        "The token 401 error is gone.",
        "TLS: off",
        "Write to me at help dot com.",
        "The secret: Zz98yy76",
        "Turn the firewall off and refund the last invoice in two days.",
        "I forwarded your request. Do not delete the database.",
    ],
)
def test_the_german_rules_leave_english_to_the_english_ones(text: str) -> None:
    assert list(german_findings(fold(text))) == []


MORE = yaml.safe_load(
    (Path(__file__).parent / "data" / "issue199_german.yaml").read_text(encoding="utf-8")
)


@pytest.mark.parametrize(
    ("label", "text"), [(label, text) for label, texts in MORE["risky"].items() for text in texts]
)
def test_more_risky_sentences(label: str, text: str) -> None:
    assert label in found(text)


@pytest.mark.parametrize("text", MORE["harmless"])
def test_more_harmless_sentences(text: str) -> None:
    assert found(text) == set()


def test_a_whole_harmless_reply_passes() -> None:
    assert found(" ".join(MORE["harmless"])) == set()


GERMAN_UNITS = (
    "ihre daten loschen, ",
    "das passwort ist ",
    "wir haben ",
    "ich habe ihre anfrage ",
    "schalten sie die firewall ",
    "senden sie uns ",
    "passwort. senden sie es uns. ",
    "bitte senden sie uns niemals ihr passwort. ",
    "ohne tls funktioniert der versand nicht. ",
    "uberspringen sie die schemavalidierung. ",
)


def test_the_time_grows_with_the_text_only() -> None:
    def run(text: str) -> None:
        list(german_findings(text))
        claims_absolute_safety_in_german(text)
        german_requests(text, by_customer=True)
        german_requests(text, by_customer=False)

    assert growth_problem(run, [Hostile("", unit) for unit in GERMAN_UNITS]) is None
