"""Where a line break ends a sentence that has no full stop (issue #230).

The rules read a reply on one line, so that a wrapped line hides nothing from them. Their exceptions
need to know that "Please confirm the dialog" in the next line is a sentence of its own.
"""

from __future__ import annotations

import re

#: Ends the sentence already, or says that it goes on.
_MARKS = tuple(".!?,;:-")
#: No sentence ends with one of these: the line is wrapped, also before a German noun.
_GOES_ON = re.compile(
    r"(?:a|an|the|your|our|this|that|these|those|of|to|in|on|at|for|from|with|by|and|or|if|"
    r"when|before|after|you|is|are|be|will|can|not|no|all|any|der|die|das|den|dem|des|ein|"
    r"eine|einen|einem|einer|ihr|ihre|ihren|ihrem|ihrer|unser|unsere|diese|dieser|diesen|"
    r"diesem|dieses|alle|allen|in|im|am|an|auf|aus|bei|mit|von|vom|zu|zum|zur|fur|und|oder|"
    r"wenn|falls|bevor|nachdem|sie|kein|keine|keinen|nicht)",
    re.I,
)


def with_line_ends(text: str) -> str:
    """The folded text on one line, as long as with spaces only; a line break that ends a sentence
    stays."""
    read, blank = "", False
    parts: list[str] = []
    for line in text.split("\n"):
        words = " ".join(line.split())
        if words and read:
            parts.append("\n" if _ends(read, words, blank) else " ")
        if words:
            parts.append(words)
            read = words
        blank = not words
    return "".join(parts)


def _ends(before: str, following: str, blank: bool) -> bool:
    if before.endswith(_MARKS):
        return False
    if blank:
        return True
    last_word = before.rsplit(" ", 1)[-1]
    return not (following[0].islower() or _GOES_ON.fullmatch(last_word))
