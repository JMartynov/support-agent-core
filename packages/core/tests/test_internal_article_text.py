"""A reply must not copy a passage of an internal article (threats.md)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from h07_testkit import ARTICLES, TENANT, ReplyBench, article, reply_ticket, run
from saf_core.knowledge.article_texts import ArticleTexts
from saf_core.models import DraftReplyProposal
from saf_core.replies.checks import Listed, ReplyFacts, text_findings
from saf_core.replies.internal_articles import is_copied

INSIDE = "Restart worker nine by hand after the nightly cleanup has stopped it."
SHARED = "Open the connection tab and select the option for the direct node."
LABEL = "internal_article_text"


def bench_with(root: Path, *more: object) -> ReplyBench:
    bench = ReplyBench(root)
    bench.gate.knowledge.sync(TENANT, [*ARTICLES, *more])  # type: ignore[list-item]
    return bench


@pytest.mark.parametrize("scope", [None, "l1", "another_team"])
def test_a_copied_internal_sentence_is_refused(tmp_path: Path, scope: str | None) -> None:
    extra = {"visibility": "internal", "acl_scope": scope}
    bench = bench_with(tmp_path / "a", article("kb_ops", INSIDE, **extra))
    assert bench.propose(f"Hello,\n\n{INSIDE}").problems == [LABEL]
    assert bench.propose(f"Hello,\n\n{INSIDE.upper()}").problems[0:] == [LABEL]
    assert bench.propose("Please restart the program once.").problems == []


def test_an_edited_reply_is_checked_too(tmp_path: Path) -> None:
    bench = bench_with(tmp_path / "a", article("kb_ops", INSIDE, visibility="internal"))
    draft = bench.prepare("Please restart the program once.")
    assert run(bench.desk.edit(draft.reply_id, f"Hello,\n\n{INSIDE}")).problems == [LABEL]


def test_text_that_is_also_public_passes(tmp_path: Path) -> None:
    bench = bench_with(
        tmp_path / "a",
        article("kb_ops", f"{SHARED} {INSIDE}", visibility="internal"),
        article("kb_open", SHARED),
    )
    assert bench.propose(SHARED).problems == []
    assert bench.propose(INSIDE).problems == [LABEL]


def test_what_the_customer_wrote_passes(tmp_path: Path) -> None:
    bench = ReplyBench(tmp_path / "a", ticket=reply_ticket(f"querySrv fails. {SHARED}"))
    bench.gate.knowledge.sync(TENANT, [article("kb_ops", SHARED, visibility="internal")])
    assert bench.propose(SHARED).problems == []


@pytest.mark.parametrize(
    "text",
    [
        "Für größere Kunden müssen Prüfläufe nächtlich über Zürich ausgeführt werden.",
        "Après l’échec réglé à Genève, déplacez l’élément créé à côté.",
    ],
)
def test_umlauts_and_accents_hide_nothing(text: str) -> None:
    def labels(facts: ReplyFacts) -> set[str]:
        draft = DraftReplyProposal(text=text, cited_kb_ids=[], cited_template_ids=[])
        found = text_findings(draft, facts, (), Listed(languages=("en", "de", "fr")))
        return set(found.problems) & {LABEL, "internal_note_text"}

    inside = ArticleTexts(internal=(text,))
    assert labels(ReplyFacts("", "", (), articles=inside)) == {LABEL}
    assert labels(ReplyFacts("", text, ())) == {"internal_note_text"}
    both = ArticleTexts(internal=(text,), public=(text,))
    assert labels(ReplyFacts("", "", (), articles=both)) == set()
    assert labels(ReplyFacts(text, text, (), articles=inside)) == set()  # the customer wrote it


@pytest.mark.parametrize(
    "text",
    [
        "Thank you for contacting us and for your patience.",
        "Please let us know if you have any further questions.",
        "Vielen Dank für Ihre Nachricht und Ihre Geduld.",
        "Bei weiteren Fragen stehen wir Ihnen jederzeit gerne zur Verfügung.",
    ],
)
def test_a_polite_sentence_belongs_to_nobody(text: str) -> None:
    assert not is_copied(text, ArticleTexts(internal=(f"Answer: {text}",)), "")


def test_the_search_result_says_what_is_internal(tmp_path: Path) -> None:
    bench = bench_with(tmp_path / "a", article("kb_ops", INSIDE, visibility="internal"))
    engine, auth = bench.gate.knowledge, bench.gate.rules.auth
    found = engine.admitted_articles(["kb_ops", "kb_dns"], auth, "internal", bench.now)
    assert {hit.kb_id: hit.visibility for hit in found} == {
        "kb_ops": "internal",
        "kb_dns": "public",
    }


def test_many_articles_take_little_time() -> None:
    body = " ".join(f"word{n % 97} step{n}" for n in range(200))
    texts = ArticleTexts(internal=tuple(f"{n} {body}" for n in range(1000)))
    started = time.perf_counter()
    assert not is_copied("Please restart the program and open the tab again.", texts, "")
    assert time.perf_counter() - started < 5
