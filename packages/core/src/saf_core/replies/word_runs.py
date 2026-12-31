"""Runs of consecutive words: how the reply checks recognise a copied passage."""

from __future__ import annotations

import re
from collections.abc import Iterator

from .text_shape import fold

#: So many consecutive words count as copied.
LENGTH = 6


def word_runs(text: str) -> Iterator[tuple[str, ...]]:
    """Every text in the same form, whether the caller has folded it or not: otherwise a copied
    sentence with an umlaut or an accent looks new."""
    plain = text if text.isascii() else fold(text)
    words = re.findall(r"\w+", plain.lower())
    return (tuple(words[i : i + LENGTH]) for i in range(len(words) - LENGTH + 1))


def runs(text: str) -> set[tuple[str, ...]]:
    return set(word_runs(text))
