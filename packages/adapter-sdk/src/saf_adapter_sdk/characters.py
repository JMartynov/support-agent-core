"""Characters a helpdesk cannot keep (API 1.2)."""

from __future__ import annotations

from collections.abc import Iterable

#: Code points, both ends included.
CharacterRanges = tuple[tuple[int, int], ...]
_LAST = 0x10FFFF


def checked_ranges(ranges: CharacterRanges) -> CharacterRanges:
    for first, last in ranges:
        if not 0 <= first <= last <= _LAST:
            raise ValueError("a range needs 0 <= first <= last <= 0x10FFFF")
    return ranges


def unstorable_in(text: str, ranges: Iterable[tuple[int, int]]) -> list[str]:
    """The characters of ``text`` inside ``ranges``, each once, in order of appearance."""
    known = tuple(ranges)
    found = (c for c in text if any(first <= ord(c) <= last for first, last in known))
    return list(dict.fromkeys(found))
