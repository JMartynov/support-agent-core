"""Issue #205: the knowledge search finds words in every script that separates its words."""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import product
from pathlib import Path
from typing import Literal
from unicodedata import normalize

import pytest
from hostile_text import Hostile, growth_problem
from saf_adapter_sdk import CanonicalKnowledgeItem
from saf_core.knowledge.engine import KnowledgeEngine, fts_query, one_form
from saf_core.knowledge.review_queue import Proposal, _check_proposal
from saf_core.models import AuthContext
from saf_storage_sqlite import init_db

Form = Literal["NFC", "NFD"]
FORMS: tuple[Form, ...] = ("NFC", "NFD")
NOW = datetime(2026, 6, 1, tzinfo=UTC)
AUTH = AuthContext(tenant_id="t", acl_scopes=())
ARTICLES = {
    "ru": ("Ошибка при открытии", "Который файл повреждён? Перезапустите программу."),
    "de": ("Größe ändern", "Übermäßig große Dateien öffnen: Schaltfläche drücken."),
    "fr": ("Clé expirée", "La clé de licence a expiré après la mise à jour."),
    "el": ("Λάθος σύνδεσης", "Ελέγξτε τη διεύθυνση του διακομιστή."),
    "hi": ("त्रुटि संदेश", "प्रोग्राम हिन्दी में नहीं खुलता।"),
    "ko": ("오류 코드", "프로그램을 다시 시작하세요."),
    "en": ("Viewer closes", "Install Example Desktop 4.2 when code E-7741 is shown."),
}


def _found(tmp_path: Path, query: str, form: Form = "NFC") -> list[str]:
    engine = KnowledgeEngine(init_db(tmp_path / "k.db", fs_type_detector=lambda _p: "ext4"))
    items = [
        CanonicalKnowledgeItem(
            id=name,
            source_type="article",
            title=normalize(form, title),
            body=normalize(form, body),
            visibility="public",
            status="active",
            language=name,
            source_updated_at=NOW,
        )
        for name, (title, body) in ARTICLES.items()
    ]
    engine.sync("t", items)
    return [h.kb_id for h in engine.search_verified_knowledge(query, AUTH, "public", NOW)]


@pytest.mark.parametrize("forms", list(product(FORMS, FORMS)), ids="-".join)
@pytest.mark.parametrize(
    ("question", "article"),
    [
        ("ошибка", "ru"),
        ("КОТОРЫЙ", "ru"),
        ("повреждён", "ru"),
        ("GRÖßE", "de"),
        ("ÄNDERN", "de"),
        ("übermäßig", "de"),
        ("Schaltfläche", "de"),
        ("clé", "fr"),
        ("EXPIRÉ", "fr"),
        ("λάθος", "el"),
        ("हिन्दी", "hi"),
        ("오류", "ko"),
        ("Программа Example показывает E-7741", "en"),
    ],
)
def test_a_word_is_found_in_every_script(
    tmp_path: Path, question: str, article: str, forms: tuple[Form, Form]
) -> None:
    question_form, article_form = forms
    assert _found(tmp_path, normalize(question_form, question), article_form) == [article]


def test_a_word_with_an_accent_is_not_split() -> None:
    assert fts_query("Größenänderung après") == '"größenänderung" OR "après"'


@pytest.mark.parametrize("text", [*(" ".join(a) for a in ARTICLES.values()), "🙂" * 70, "—" * 31])
def test_one_form_is_the_standard_form(text: str) -> None:
    assert one_form(normalize("NFD", text)) == normalize("NFC", text)


def test_short_words_are_left_out() -> None:
    assert fts_query("не да né 오 to ошибка") == '"ошибка"'


def test_a_proposed_article_is_stored_in_the_same_form() -> None:
    title, body = ARTICLES["ru"]
    draft = Proposal(
        title=normalize("NFD", title),
        body=normalize("NFD", body),
        acl_scope="support",
        language="ru",
    )
    assert _check_proposal(draft) == (title, body)


def test_an_english_question_gives_the_same_words_as_before() -> None:
    text = "It's the node_name in v4.2: E-7741 (code 0x80070005), can't open a_b C:\\Temp\\x1.log"
    words = ["node", "name", "7741", "code", "0x80070005", "open", "temp", "log"]
    expected = " OR ".join(f'"{w}"' for w in words)
    assert fts_query(text) == expected


@pytest.mark.parametrize(
    "text", ["", "   ", "\u0301\u0301\u0301", "🙂🙂🙂", '"" * ( ) OR NEAR', "ß я"]
)
def test_a_text_without_a_word_finds_nothing_and_is_no_error(tmp_path: Path, text: str) -> None:
    assert _found(tmp_path, text) == []


def test_a_question_cannot_use_the_query_language(tmp_path: Path) -> None:
    assert _found(tmp_path, 'ошибка" NOT "открытии') == ["ru"]
    assert _found(tmp_path, "body:ошибка*") == ["ru"]


@pytest.mark.parametrize(
    "text",
    ["Example Desktopを開く", "Desktop에서 오류", "в Desktopе", "desktop²", "1️⃣desktop", "❤️desktop"],
)
def test_a_product_name_joined_to_other_characters_is_found(tmp_path: Path, text: str) -> None:
    assert "en" in _found(tmp_path, text)


@pytest.mark.parametrize("word", ["слово", "단어", "größe"])
def test_a_long_question_keeps_the_error_code(tmp_path: Path, word: str) -> None:
    long = " ".join(f"{word}{n}" for n in range(100))
    assert "en" in _found(tmp_path, f"{long} E-7741")


def test_a_long_log_keeps_the_question(tmp_path: Path) -> None:
    log = " ".join(f"word{n}" for n in range(100))
    assert "ru" in _found(tmp_path, f"{log} ошибка")


def test_the_number_of_words_is_limited() -> None:
    terms = fts_query(" ".join(f"word{n} слово{n}" for n in range(100))).split(" OR ")
    assert (len(terms), terms[0], terms[32]) == (64, '"word0"', '"слово0"')


def test_a_long_hostile_text_grows_linearly() -> None:
    units = ["я", "é", "e\u0301", "\u0301", "ß-", "हि", "слово ", "Я: я\n", "\u200d"]
    texts = [Hostile("", unit) for unit in units]
    texts += [Hostile("a", "\u0301", "\u0323"), Hostile("", "\u0301\u0323")]
    assert growth_problem(fts_query, texts) is None
