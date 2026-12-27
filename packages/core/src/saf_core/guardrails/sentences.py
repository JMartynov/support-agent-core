"""Parts shared by the neutral wording rules (issue #57): sentences and bounded word gaps.

The rules look at one sentence at a time and, for words such as "one" or "it", at the sentences
before it. Every repeat is bounded, so the rules stay linear on hostile text (issue #58).
"""

from __future__ import annotations

import re

_SENTENCE = re.compile(r"[^.!?;|\n]++")
#: How many sentences back "one", "it" or "this" may refer to.
LOOK_BACK = 3


def sentences(text: str) -> list[str]:
    """Lower-case sentences with plain apostrophes and single spaces."""
    plain = text.replace("\u2019", "'").lower()
    parts = (" ".join(part.split()) for part in _SENTENCE.findall(plain))
    return [part for part in parts if part]


def before(items: list[str], index: int) -> str:
    """The sentence and the ones it may refer to."""
    return " | ".join(items[max(0, index - LOOK_BACK) : index + 1])


def words(most: int) -> str:
    """At most ``most`` words, each with the space or comma after it."""
    return rf"(?:[\w'@/-]{{1,40}}+[, :\"()]{{1,3}}+){{0,{most}}}"


def rule(*alternatives: str) -> re.Pattern[str]:
    return re.compile("|".join(rf"(?:{a})" for a in alternatives))
