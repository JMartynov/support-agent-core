"""What a reply may look like (H-07): nothing the approver cannot see, count or tell apart.

Everything here works character by character or with bounded patterns, so hostile text costs
linear time.
"""

from __future__ import annotations

import re
import unicodedata

MAX_CHARS = 4000
MAX_LINES = 80
_FRAME_MIN = 4  # a line of only this many symbols looks like a separator of the screen
#: Unicode "default ignorable" characters that are not in category C, and blank-looking ones.
_UNSEEN = (
    (0x00AD, 0x00AD),
    (0x034F, 0x034F),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180F),
    (0x2800, 0x2800),
    (0x3164, 0x3164),
    (0xFE00, 0xFE0F),
    (0xFFA0, 0xFFA0),
    (0xFFF0, 0xFFF8),
    (0xE0000, 0xE0FFF),
)
#: What an English reply needs: printable ASCII, accented Latin letters (names, places) and common
#: typographic signs. Everything else is refused, so nobody has to know every odd character.
_ALLOWED = frozenset(
    "\n"
    + "".join(map(chr, range(0x20, 0x7F)))
    + "".join(map(chr, [*range(0xC0, 0xD7), *range(0xD8, 0xF7), *range(0xF8, 0x180)]))
    + "\u00a3\u00a7\u00a9\u00ab\u00ae\u00b0\u00b1\u00b5\u00b7\u00bb\u00d7\u00f7"
    + "\u2010\u2011\u2013\u2014"
    + "\u2018\u2019\u201c\u201d\u201e\u2022\u2026\u20ac\u2122\u2190\u2192\u2212\u2260\u2264\u2265"
)
_NUMBERED = re.compile(r"\s{0,20}>?\s{0,20}\d{1,5}\s{0,20}[|\u00a6\u01c0\u2502\u2503\uff5c]")
_LOOK_ALIKES = str.maketrans(
    # Cyrillic, then Greek
    "\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0458\u0455\u0501\u04bb\u051b\u0432\u043a"
    "\u043c\u043d\u0442\u0410\u0412\u0415\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425\u0406"
    "\u0408\u0405\u0423"
    "\u03bf\u03b1\u03c1\u03bd\u03b9\u03ba\u03c5\u03c7\u0391\u0392\u0395\u0396\u0397\u0399\u039a"
    "\u039c\u039d\u039f\u03a1\u03a4\u03a5\u03a7",
    "aeopcyxijsdhqbkmhtABEKMHOPCTXIJSYoapvikuxABEZHIKMNOPTYX",
)
_EAST_ASIAN = frozenset({"CJK", "HIRAGANA", "KATAKANA", "KATAKANA-HIRAGANA", "BOPOMOFO"})
_UNITS = "\u00b5\u03bc\u03a9\u2126\u00aa\u00ba"  # micro, ohm, ordinals: normal next to Latin


def fold(text: str) -> str:
    """Compatibility forms, accents and look-alike letters reduced to plain ones, for searching."""
    plain = unicodedata.normalize("NFKD", text).translate(_LOOK_ALIKES)
    kept = (c for c in plain if unicodedata.category(c) not in ("Mn", "Me", "Cf"))
    return "".join(kept).replace("\u2019", "'")


def _unseen(char: str) -> bool:
    code = ord(char)
    if any(low <= code <= high for low, high in _UNSEEN):
        return True
    return unicodedata.category(char)[0] == "C" and char != "\n"


def _odd_space(char: str) -> bool:
    return char != " " and unicodedata.category(char) in ("Zs", "Zl", "Zp")


def _unusual(text: str) -> bool:
    return not _ALLOWED.issuperset(unicodedata.normalize("NFC", text))


def _loose_marks(text: str) -> bool:
    """Combining marks that no ordinary letter absorbs (struck-through or stacked text)."""
    composed = unicodedata.normalize("NFC", text)
    return any(0x0300 <= ord(c) <= 0x036F or unicodedata.category(c) == "Me" for c in composed)


def _script(char: str) -> str:
    return unicodedata.name(char, "UNKNOWN").split()[0]


def _word_scripts(word: str) -> set[str]:
    found = {_script(c) for c in word if c.isalpha() and c not in _UNITS}
    return {"EAST_ASIAN" if s in _EAST_ASIAN else s for s in found}


def _imitates(word: str, scripts: set[str]) -> bool:
    """A whole word of another script that reads as a Latin one."""
    return "LATIN" not in scripts and fold(word).isascii() and not word.isascii()


def _look_alike(text: str) -> bool:
    words = [(w, _word_scripts(w)) for w in re.findall(r"\w+", unicodedata.normalize("NFC", text))]
    latin = sum(s == {"LATIN"} for _, s in words)
    if any(len(s) > 1 for _, s in words):
        return True
    return latin * 2 > len(words) and any(s and _imitates(w, s) for w, s in words)


def _frame_line(line: str) -> bool:
    """A line that could pass for a part of the approval screen."""
    symbols = "".join(line.split())
    only_symbols = len(symbols) >= _FRAME_MIN and not any(c.isalnum() for c in symbols)
    return only_symbols or _NUMBERED.match(line) is not None


def shape_problems(text: str) -> list[str]:
    if len(text) > MAX_CHARS:
        return ["text_too_long"]  # nothing else needs to be known, and nothing else is run
    lines = text.split("\n")
    checks = (
        (not text.strip(), "blank_text"),
        (len(lines) > MAX_LINES, "text_too_long"),
        ("\n\n\n" in text or text != text.strip("\n"), "blank_lines"),
        (any(map(_frame_line, lines)), "frame_like_line"),
        (any(map(_unseen, text)) or _loose_marks(text), "hidden_characters"),
        (any(map(_odd_space, text)), "unusual_space"),
        (_look_alike(text), "look_alike_letters"),
        (_unusual(text), "unusual_characters"),
    )
    return [label for hit, label in checks if hit]
