"""Names for characters that a refusal must show: some of them cannot be seen."""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence

#: The most characters that one refusal names.
MOST_NAMED = 10


def code_point(character: str) -> str:
    """Safe in every terminal: ``U+00AD (SOFT HYPHEN)``."""
    name = unicodedata.name(character, "")
    return f"U+{ord(character):04X}" + (f" ({name})" if name else "")


def _is_visible(character: str) -> bool:
    return character.isprintable() and not unicodedata.category(character).startswith("M")


def named(characters: Sequence[str]) -> str:
    """Each character as it is, or its code if nothing would be seen; at most ``MOST_NAMED``."""
    shown = [c if _is_visible(c) else code_point(c) for c in characters[:MOST_NAMED]]
    left_out = len(characters) - len(shown)
    return ", ".join(shown) + (f" and {left_out} more" if left_out else "")
