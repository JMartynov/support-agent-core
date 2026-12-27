"""German patterns that match every spelling (issue #199): "ä", "ae" and, in folded text, "a"."""

from __future__ import annotations

import re

_SPELLINGS = {"ä": "(?:ae?)", "ö": "(?:oe?)", "ü": "(?:ue?)", "ß": "(?:ss|ß)"}


def german(pattern: str) -> re.Pattern[str]:
    """Whole words of folded text only. No umlaut may stand inside ``[...]``."""
    for letter, spellings in _SPELLINGS.items():
        pattern = pattern.replace(letter, spellings)
    return re.compile(rf"(?<![\w-])(?:{pattern})(?![\w-])", re.I)
