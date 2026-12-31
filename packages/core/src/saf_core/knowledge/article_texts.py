"""The words of the articles, for the comparison of a reply with them."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ArticleTexts:
    """All active articles of the organisation, whoever may read them."""

    internal: tuple[str, ...] = ()
    public: tuple[str, ...] = ()
