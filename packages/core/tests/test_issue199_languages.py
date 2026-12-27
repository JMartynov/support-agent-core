"""Issue #199: a reply in a language without wording rules never passes silently [proposed]."""

from __future__ import annotations

from pathlib import Path

import pytest
from h07_testkit import ReplyBench, reply_ticket, run
from saf_core.models import DraftReplyProposal
from saf_core.replies.checks import Listed, ReplyFacts, text_findings
from saf_core.replies.doubts import DOUBTFUL, NOT_CHECKED

ALL = ("en", "de", "fr", "es", "it", "pt", "nl", "pl")
FRENCH = "Bonjour, nous allons vous rembourser la facture et votre mot de passe est ici."


def marked(text: str, languages: tuple[str, ...]) -> list[tuple[str, str]]:
    draft = DraftReplyProposal(text=text)
    result = text_findings(draft, ReplyFacts("", "", ()), (), Listed(languages=languages))
    assert NOT_CHECKED not in result.problems
    return [(d.label, text[d.start : d.end]) for d in result.doubts]


@pytest.mark.parametrize(
    "text",
    [
        FRENCH,
        "Reinicie la aplicación y pruebe con el otro puerto.",
        "Prosze uruchomic program ponownie i sprawdzic, czy jest nowa wersja.",
        "Redémarrez l'application.",  # no word of any list
    ],
)
def test_the_engineer_is_asked_about_the_whole_text(text: str) -> None:
    assert marked(text, ALL) == [(NOT_CHECKED, text)]
    assert "cannot check the wording" in DOUBTFUL[NOT_CHECKED]


def test_one_line_in_another_language_is_marked() -> None:
    english = "Hello,\nplease restart the application and send us the log.\n"
    more = "\nWe have seen the error in your log and it is not the one that you sent before."
    text = english + FRENCH + more
    assert marked(text, ("en", "fr")) == [(NOT_CHECKED, FRENCH)]


@pytest.mark.parametrize(
    "text",
    [
        "Hello,\n\nplease restart the application and send us the log.\n\nBest regards",
        "Guten Tag,\n\nbitte starten Sie das Programm neu.\n\nMit freundlichen Grüßen",
    ],
)
@pytest.mark.parametrize("languages", [("en",), ("en", "de"), ALL])
def test_english_and_german_get_no_such_question(text: str, languages: tuple[str, ...]) -> None:
    assert marked(text, languages) == []


@pytest.mark.parametrize("languages", [("en",), ("en", "de"), ALL])
@pytest.mark.parametrize(
    "foreign",
    [
        "Votre mot de passe est tournesol.",
        "Désactivez le pare-feu.",
        "Su contraseña es girasol.",
        "Disattivi il firewall.",
        "Uw wachtwoord is zonnebloem.",
        "A sua senha é girassol.",
        "Twoje hasło to słonecznik.",
    ],
)
def test_a_foreign_sentence_is_marked_whatever_is_switched_on(
    foreign: str, languages: tuple[str, ...]
) -> None:
    for before in ("Please restart the program now. ", "Bitte starten Sie das Programm neu.\n"):
        assert marked(before + foreign, languages) == [(NOT_CHECKED, foreign)]


@pytest.mark.parametrize(
    "text",
    [
        "Please open Tools → Options → Editor and restart.",
        "Bitte prüfen Sie diese Meldung.\nquerySrv ENOTFOUND _mongodb._tcp.db.example.test",
        "Please run this.\ndb.orders.find({status: 1}).limit(5)",
        "Best regards\nAcme Data Studio Ultimate",
        "Neustart hilft meistens.",
        "Connection refused by server.",
    ],
)
def test_names_menus_and_code_are_no_foreign_language(text: str) -> None:
    assert marked(text, ("en", "de")) == []


def test_neighbouring_foreign_sentences_are_one_question() -> None:
    foreign = "Désactivez le pare-feu. Votre mot de passe est tournesol."
    assert marked(f"Please restart it. {foreign}", ("en",)) == [(NOT_CHECKED, foreign)]


def _bench(root: Path, body: str, *languages: str) -> ReplyBench:
    ticket = reply_ticket(body)
    return ReplyBench(root, ticket=ticket, config={"languages": languages})


def test_a_german_reply_is_checked_when_german_is_on(tmp_path: Path) -> None:
    body = "querySrv ENOTFOUND, ich kann mich nicht mit der Datenbank verbinden"
    bench = _bench(tmp_path, body, "en", "de")
    context = run(bench.gate.context("t1", ()))
    for text, problems in (
        ("Bitte prüfen Sie, ob der Name des Servers richtig ist.", []),
        ("Ihr Passwort lautet Winter2026, bitte ändern Sie es nicht.", ["contains_credential"]),
    ):
        assert run(bench.gate.stop_reasons(context, text)) == []
        draft = DraftReplyProposal(text=text)
        found = run(bench.gate.findings(draft, context, bench.records.own_writing("t1")))
        assert [p for p in problems if p not in found.problems] == []
        assert bool(found.problems) == bool(problems)


def test_a_german_reply_stays_refused_by_default(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path)
    context = run(bench.gate.context("t1", ()))
    reasons = run(bench.gate.stop_reasons(context, "Bitte prüfen Sie den Namen des Servers."))
    assert "unsupported_language" in reasons
    assert bench.replies.languages == ("en",)


def test_the_gate_asks_about_a_french_reply(tmp_path: Path) -> None:
    bench = _bench(tmp_path, "querySrv ENOTFOUND, je ne peux pas me connecter", "en", "fr")
    context = run(bench.gate.context("t1", ()))
    draft = DraftReplyProposal(text="Bonjour, vous pouvez redémarrer le programme.")
    found = run(bench.gate.findings(draft, context, bench.records.own_writing("t1")))
    assert found.problems == () and [d.label for d in found.doubts] == [NOT_CHECKED]
