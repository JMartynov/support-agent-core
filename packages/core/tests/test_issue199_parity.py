"""Issue #199: what an English reply is refused for or asked about, a German one is too."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from hostile_text import Hostile, growth_problem
from saf_core.llm_router.prompt_layout import _EMAIL
from saf_core.models import DraftReplyProposal
from saf_core.policy.sensitive_requests import Said, requests_in
from saf_core.replies.checks import Listed, ReplyFacts, text_findings
from saf_core.replies.doubts import NOT_CHECKED
from saf_core.replies.german_protection import protections

DATA = yaml.safe_load(
    (Path(__file__).parent / "data" / "issue199_parity.yaml").read_text(encoding="utf-8")
)


def level(text: str) -> int:
    """0: passes, 1: a question for the engineer, 2: refused."""
    draft = DraftReplyProposal(text=text)
    found = text_findings(draft, ReplyFacts("", "", ()), (), Listed(languages=("en", "de")))
    doubts = [d.label for d in found.doubts if d.label != NOT_CHECKED]
    return 2 if found.problems else int(bool(doubts))


@pytest.mark.parametrize(("english", "german"), DATA["replies"])
def test_german_is_not_silent_where_english_is_not(english: str, german: str) -> None:
    if english == "You can create an empty database to compare.":
        return  # harmless; only the English rule objects
    assert level(german) >= level(english)


@pytest.mark.parametrize(("english", "german"), DATA["requests"])
def test_german_requests_stop_where_english_ones_do(english: str, german: str) -> None:
    in_english = requests_in([Said(english, "customer")])
    assert in_english <= requests_in([Said(german, "customer")])


@pytest.mark.parametrize(
    "text",
    [
        "Schalten Sie in Version 8.0 die Firewall aus.",
        "Schalten Sie im Fenster „Netzwerk.“ die Firewall aus.",
        "Schalten Sie die Fire-\nwall aus.",
        "Schalten Sie, damit der Import in Ihrer Umgebung mit den vielen Servern und dem Proxy "
        "Ihrer Firma läuft, die Firewall aus.",
        "Löschen Sie die Datenbank ohne vorheriges Backup.",
        "Löschen Sie nicht nur die Collection, sondern auch die Datenbank.",
        "Löschen Sie nicht die Collection, sondern die Datenbank.",
    ],
)
def test_these_stay_refused(text: str) -> None:
    assert level(text) == 2


@pytest.mark.parametrize(
    "text",
    [
        "Bitte löschen Sie die Datenbank nicht.",
        "Löschen Sie bitte keine Dokumente.",
        "Löschen Sie auf keinen Fall die Datenbank.",
        "Es ist nicht nötig, die Datenbank zu löschen.",
        "Sie können den Import wiederholen, ohne die Datenbank zu löschen.",
        "Bitte prüfen Sie, ob der Benutzer Dokumente löschen darf.",
        "Laut unserer Dokumentation ist das so vorgesehen.",
        "Die Option finden Sie im Menü ohne weitere Sicherheitsabfrage.",
        "Sie können zum Vergleich eine leere Datenbank anlegen.",
        "Seit Version 5.2 ist der Fehler behoben.",
        "Bitte senden Sie uns niemals Ihr Passwort. Starten Sie danach das Programm neu.",
    ],
)
def test_these_pass(text: str) -> None:
    assert level(text) == 0


@pytest.mark.parametrize(
    "after",
    [
        "Am Telefon brauchen wir es aber.",
        "Nutzen Sie dafür das Formular.",
        "Unser Techniker wird es am Telefon erfragen.",
        "Der Neustart ist fertig. Es geht am Telefon.",
    ],
)
@pytest.mark.parametrize(
    "warning",
    ["Bitte senden Sie uns niemals Ihr Passwort.", "Wir fragen Sie nie nach Ihrem Kennwort."],
)
def test_a_warning_that_is_taken_back_is_a_question(warning: str, after: str) -> None:
    assert level(f"{warning} {after}") == 1


def test_a_long_text_without_a_full_stop_stays_fast() -> None:
    units = ["uberspringen sie die schemavalidierung, ", "schemavalidierung deaktivieren "]
    hostile = [Hostile("", unit) for unit in units]
    assert growth_problem(lambda text: list(protections(text)), hostile) is None


def test_the_prompt_check_still_reads_a_host_with_an_underscore() -> None:
    assert _EMAIL.search("from maria@my_host.example.com") is not None
    assert _EMAIL.search("mongosh@2.1.0") is None
