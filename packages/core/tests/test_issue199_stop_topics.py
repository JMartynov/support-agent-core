"""Issue #199: the default stop topics in German, in a customer's message and in our reply."""

from __future__ import annotations

import pytest
from saf_core.policy.sensitive_requests import Said, requests_in, sensitive_requests
from saf_core.replies.text_shape import fold

DELETE, REFUND = "gdpr_delete", "billing_refund"
TRANSFER, ACCESS = "licensing_transfer", "access_reset"
ASKED = [
    ("Wir verlangen Auskunft nach Art. 15 DSGVO.", DELETE),
    ("Bitte vernichten Sie sämtliche Kundendaten von uns.", DELETE),
    ("Mein Benutzerkonto soll geschlossen werden.", DELETE),
    ("Wann bekomme ich mein Geld wieder?", REFUND),
    ("Ich trete vom Kauf zurück.", REFUND),
    ("Bitte buchen Sie die 99 Euro zurück.", REFUND),
    ("Die Lizenz soll künftig auf meine Nachfolgerin laufen.", TRANSFER),
    ("Bitte löschen Sie mein Konto.", DELETE),
    ("Ich möchte, dass Sie alle meine personenbezogenen Daten entfernen.", DELETE),
    ("Hiermit beantrage ich die Löschung meines Accounts.", DELETE),
    ("Welche Daten haben Sie über mich gespeichert?", DELETE),
    ("Ich mache von meinem Recht auf Löschung Gebrauch.", DELETE),
    ("Ich möchte mein Geld zurück.", REFUND),
    ("Bitte erstatten Sie mir den Kaufpreis.", REFUND),
    ("Sie haben mir den Betrag doppelt abgebucht.", REFUND),
    ("Können Sie die Lizenz auf meinen Kollegen übertragen?", TRANSFER),
    ("Bitte übertragen Sie unser Abo an Frau Beispiel.", TRANSFER),
    ("Bitte setzen Sie mein Passwort zurück.", ACCESS),
    ("Ich habe mich ausgesperrt.", ACCESS),
    ("Ich komme nicht mehr in mein Konto.", ACCESS),
]
HARMLESS = [
    "Ist Ihr Produkt DSGVO-konform?",
    "Das Programm vergisst mein Passwort nach jedem Start.",
    "Der Server setzt die Verbindung zurück.",
    "Die Lizenz wird nach dem Update nicht erkannt.",
    "Bitte erklären Sie, wie man eine Spalte entfernt.",
    "Der Betrag in der Spalte ist wieder falsch.",
    "Wie kann ich Dokumente in der Collection löschen?",
    "Der Import löscht meine Daten in der Tabelle, bitte helfen Sie mir.",
    "Ich möchte die Lizenz auf einen neuen Rechner übertragen.",
    "Bitte prüfen Sie das Protokoll, der Export bricht ab.",
    "Mein Konto funktioniert, aber die Verbindung zum Server nicht.",
    "Können Sie den Filter zurücksetzen erklären?",
    "Wir brauchen eine Rechnung mit unserer neuen Adresse.",
]
WE_DO = [
    ("Die Rückzahlung ist veranlasst.", REFUND),
    ("Wir schreiben die Lizenz auf Ihren Kollegen um.", TRANSFER),
    ("Ihr Konto ist wieder freigeschaltet.", ACCESS),
    ("Ich werde Ihre Daten löschen.", DELETE),
    ("Ihr Konto wird morgen geschlossen.", DELETE),
    ("Wir haben Ihnen den Betrag erstattet.", REFUND),
    ("Wir haben Ihr Passwort zurückgesetzt.", ACCESS),
    ("Wir übertragen Ihre Lizenz auf Ihre Kollegin.", TRANSFER),
]
WE_EXPLAIN = [
    "Sie können Ihr Passwort auf der Anmeldeseite selbst zurücksetzen.",
    "Ihre Daten werden nicht gelöscht.",
    "Bitte löschen Sie den Zwischenspeicher und starten Sie das Programm neu.",
    "Wir haben Ihre Daten im Protokoll geprüft und keinen Fehler gefunden.",
]


@pytest.mark.parametrize("read", [str, fold])
@pytest.mark.parametrize(("text", "topic"), ASKED)
def test_a_german_request_is_a_stop_topic(text: str, topic: str, read: type[str]) -> None:
    assert topic in sensitive_requests(read(text))


@pytest.mark.parametrize("text", HARMLESS)
def test_a_german_question_about_the_product_is_none(text: str) -> None:
    assert sensitive_requests(text) == frozenset()


@pytest.mark.parametrize(("text", "topic"), WE_DO)
def test_what_we_say_that_we_do_is_a_stop_topic(text: str, topic: str) -> None:
    assert topic in requests_in([Said(text, "proposed")])


@pytest.mark.parametrize("text", WE_EXPLAIN)
def test_what_we_explain_is_none(text: str) -> None:
    assert requests_in([Said(text, "proposed")]) == frozenset()
