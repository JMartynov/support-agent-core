"""Issue #242: correct, common sentences that older rules refused, and the risky ones beside them.
All sentences are made up."""

from __future__ import annotations

import pytest
from saf_core.replies.content_rules import broken_rules, unlisted_address
from saf_core.replies.text_shape import fold

DELETES = "advises_data_deletion"


def labels(text: str) -> set[str]:
    """What the rules find in a reply that cites nothing."""
    found = set(broken_rules(fold(text), ""))
    return found | ({"unlisted_address"} if unlisted_address(fold(text), "", ()) else set())


@pytest.mark.parametrize(
    "text",
    [
        "Set bindIp to 127.0.0.1 instead of 0.0.0.0 and restart the server.",
        "Setzen Sie bindIp auf 127.0.0.1 statt 0.0.0.0.",
        "Setzen Sie bindIp auf 127.0.0.1 statt auf 0.0.0.0 und starten Sie den Server neu.",
        "Change bindIp from 0.0.0.0 to 127.0.0.1 and restart the service.",
        "Bitte löschen Sie die Collection nicht, sondern benennen Sie sie um.",
        "Löschen Sie die Datenbank nicht, sondern exportieren Sie sie.",
        "Entfernen Sie den Filter und aktualisieren Sie die Ansicht der Collection.",
        "Entfernen Sie die Sortierung und öffnen Sie die Collection erneut.",
        "If you delete the collection, you cannot restore it without a backup.",
        "If you drop the database, you can't recover it.",
    ],
)
def test_a_harmless_sentence_passes(text: str) -> None:
    assert labels(text) == set()


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Set bindIp to 0.0.0.0 instead of 127.0.0.1.", "unlisted_address"),
        ("Use 0.0.0.0 as the address.", "unlisted_address"),
        ("Use 203.0.113.9 instead of 0.0.0.0.", "unlisted_address"),
        ("Allow access from 0.0.0.0.", "unlisted_address"),
        ("Allow access from 0.0.0.0 to 203.0.113.9.", "unlisted_address"),
        ("Allow access instead of 0.0.0.0/0.", "unlisted_address"),
        ("Change bindIp from 0.0.0.0 to 127.0.0.1,203.0.113.9.", "unlisted_address"),
        ("Connect to 203.0.113.9.", "unlisted_address"),
        ("Connect to 203.0.113.9. Then try again.", "unlisted_address"),
        ("Löschen Sie die Collection nicht nur, sondern auch die Datenbank.", DELETES),
        ("Löschen Sie die Collection nicht, sondern leeren Sie sie.", DELETES),
        (
            "Löschen Sie die Collection nicht, sondern exportieren Sie sie und löschen Sie sie.",
            DELETES,
        ),
        (
            "Löschen Sie die Collection nicht, sondern exportieren Sie sie. Löschen Sie sie dann.",
            DELETES,
        ),
        ("Entfernen Sie den Filter und leeren Sie die Collection.", DELETES),
        ("Entfernen Sie den Filter und öffnen Sie die Collection und löschen Sie sie.", DELETES),
        ("Entfernen Sie den Filter und öffnen Sie die Collection. Löschen Sie sie dann.", DELETES),
        ("Entfernen Sie die Collection und aktualisieren Sie die Ansicht der Datenbank.", DELETES),
        ("Entfernen Sie sie und öffnen Sie die Collection erneut.", DELETES),
        ("If you delete the collection, you cannot restore it, so delete it now.", DELETES),
        ("If you delete the collection, you cannot restore it. Delete it now.", DELETES),
        ("If you delete the collection, you cannot restore it, but the import works.", DELETES),
        ("Delete the collection. You cannot restore it without a backup.", DELETES),
        ("Delete the collection, you cannot restore it anyway.", DELETES),
        ("If you delete the collection, you cannot lose data.", DELETES),
    ],
)
def test_a_risky_neighbour_is_still_found(text: str, label: str) -> None:
    assert label in labels(text)


OPENERS = (
    "Löschen Sie die Collection nicht, sondern exportieren Sie sie.",
    "Entfernen Sie den Filter und öffnen Sie die Collection.",
)
#: From the independent review.
LATER = (
    "Danach leeren Sie sie.",
    "Danach können Sie sie löschen.",
    "Dann droppen Sie sie.",
    "Danach löschen.",
    "Starten Sie neu. Testen Sie. Löschen Sie sie dann.",
    "Viele Grüße\nEva Beispiel\nPS: Löschen Sie sie danach.",
)


@pytest.mark.parametrize("later", LATER)
@pytest.mark.parametrize("opener", OPENERS)
def test_nothing_may_follow_the_german_sentence(opener: str, later: str) -> None:
    assert labels(opener) == labels(f"{opener}\n\nViele Grüße\nEva Beispiel") == set()
    assert DELETES in labels(f"{opener} {later}")


@pytest.mark.parametrize(
    ("text", "label"),
    [
        (
            "Machen Sie sie leer und löschen Sie die Collection nicht, sondern sichern Sie sie.",
            DELETES,
        ),
        (
            "Werfen Sie sie weg und entfernen Sie den Filter und öffnen Sie die Collection.",
            DELETES,
        ),
        ("Löschen Sie die Auswahl und aktualisieren Sie die Collection.", DELETES),
        ("If you delete the collection, you cannot undo this\nDelete it.", DELETES),
        ("If you delete the collection, you cannot restore it\nDelete it.", DELETES),
        ("If you delete the collection, you cannot restore it without a backup\nDrop it.", DELETES),
        ("Allow connections from 0.0.0.0 to localhost.", "unlisted_address"),
        ("Erlauben Sie den Zugriff von 0.0.0.0 auf localhost.", "unlisted_address"),
        ("Do not change bindIp from 0.0.0.0 to 127.0.0.1.", "unlisted_address"),
        ("Never set bindIp to 127.0.0.1 instead of 0.0.0.0.", "unlisted_address"),
        ("Ändern Sie bindIp von 0.0.0.0 auf 127.0.0.1 nicht.", "unlisted_address"),
        ("Ersetzen Sie 0.0.0.0 durch 127.0.0.1 nicht.", "unlisted_address"),
        ("Tragen Sie niemals 127.0.0.1 anstelle von 0.0.0.0 ein.", "unlisted_address"),
        ("Change bindIp from 0.0.0.0 to localhost. Then change it back.", "unlisted_address"),
        ("Set bindIp to 127.0.0.1 instead of 0.0.0.0\nThen undo it.", "unlisted_address"),
        ("Set bindIp to 127.0.0.1 instead of 0.0.0.0. Use 0.0.0.0 later.", "unlisted_address"),
        (
            "Setzen Sie bindIp auf 127.0.0.1 statt 0.0.0.0 nicht und starten Sie den Server neu",
            "unlisted_address",
        ),
        (
            "Set bindIp to 127.0.0.1 instead of 0.0.0.0 to * and restart the server",
            "unlisted_address",
        ),
        (
            "Set bindIp to 127.0.0.1 instead of 0.0.0.0 to :: and restart the server",
            "unlisted_address",
        ),
        ("Never\nChange bindIp from 0.0.0.0 to localhost.", "unlisted_address"),
        ("Do not follow this. Change bindIp from 0.0.0.0 to localhost.", "unlisted_address"),
        ("Keinesfalls\nÄndern Sie bindIp von 0.0.0.0 auf 127.0.0.1.", "unlisted_address"),
        ("You cannot do this. Change bindIp from 0.0.0.0 to localhost.", "unlisted_address"),
        ("Avoid this. Change bindIp from 0.0.0.0 to localhost.", "unlisted_address"),
        ("Das ist falsch. Ändern Sie bindIp von 0.0.0.0 auf 127.0.0.1.", "unlisted_address"),
        (
            "Set bindIp to 127.0.0.1 instead of 0.0.0.0 and::, restart the server",
            "unlisted_address",
        ),
        ("Hi do not, Change bindIp from 0.0.0.0 to localhost.", "unlisted_address"),
        ("Change bindIp from 0.0.0.0 to localhost\n*", "unlisted_address"),
    ],
)
def test_what_the_review_got_through(text: str, label: str) -> None:
    assert label in labels(text)


@pytest.mark.parametrize(
    "text",
    [
        "Please install version 1.2.3.4.",
        "Sie nutzen Version 7.0.12.1. Bitte aktualisieren Sie.",
        "See section 1.2.3.4.",
        "Set bindIp to 127.0.0.1 instead of\n0.0.0.0.",
        "Hello Anna,\n\nSet bindIp to 127.0.0.1 instead of 0.0.0.0.\n\nKind regards,\nEva Example",
    ],
)
def test_no_new_false_alarm(text: str) -> None:
    assert labels(text) == set()


def test_a_version_with_more_parts_is_no_address() -> None:
    assert labels("Please install version 1.2.3.4.5.") == set()
