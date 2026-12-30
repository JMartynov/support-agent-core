"""Runs of consecutive words: how the reply checks recognise a copied passage."""

from __future__ import annotations

import re
from collections.abc import Iterator

#: So many consecutive words count as copied.
LENGTH = 6


def word_runs(text: str) -> Iterator[tuple[str, ...]]:
    words = re.findall(r"\w+", text.lower())
    return (tuple(words[i : i + LENGTH]) for i in range(len(words) - LENGTH + 1))


def runs(text: str) -> set[tuple[str, ...]]:
    return set(word_runs(text))
