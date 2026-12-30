"""Has a reply copied a passage from an internal article? Compared as with internal notes: the same
run of words, unless the customer may know it from the conversation or from a public article.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from ..knowledge.article_texts import ArticleTexts
from .word_runs import runs, word_runs

#: Polite sentences belong to nobody, also when an internal article has them.
_COURTESY = """
Thank you for contacting us and for your patience. Thank you very much for your message.
Please let us know if you have any further questions. Please let me know if this helps.
Please do not hesitate to contact us if you have any other questions or need further help.
We are sorry for the inconvenience this has caused. We are happy to help you with this.
Vielen Dank für Ihre Nachricht und Ihre Geduld.
Bitte melden Sie sich, wenn Sie weitere Fragen haben.
Bei weiteren Fragen stehen wir Ihnen jederzeit gerne zur Verfügung.
Wir entschuldigen uns für die Unannehmlichkeiten, die Ihnen entstanden sind.
"""


def _in(texts: Iterable[str], wanted: set[tuple[str, ...]]) -> Iterator[tuple[str, ...]]:
    return (run for text in texts for run in word_runs(text) if run in wanted)


def is_copied(reply: str, articles: ArticleTexts, known: str) -> bool:
    """``known``: what the customer may see: the conversation, cited articles and templates."""
    wanted = runs(reply) - runs(known) - _POLITE
    copied = set(_in(articles.internal, wanted)) if wanted else set()
    return bool(copied - set(_in(articles.public, copied))) if copied else False


_POLITE = runs(_COURTESY)
