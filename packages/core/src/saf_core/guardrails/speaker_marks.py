"""Who wrote what: only the program may say so.

The model reads a ticket as one text in which each message begins with a mark such as ``[staff]``. A
customer can type the same mark. In what people wrote, a mark gets round brackets: ``(staff)``. The
words stay, but the line no longer looks like a message of somebody else.
"""

from __future__ import annotations

import html
import re

from .folding import fold

_PAIRS = (
    "[]\uff3b\uff3d\ufe47\ufe48\u3010\u3011\u3014\u3015\u3016\u3017"
    "\u301a\u301b\u27e6\u27e7\u2772\u2773\u2045\u2046"
)
_OPEN, _CLOSE = re.escape(_PAIRS[::2]), re.escape(_PAIRS[1::2])
#: The model sees a character reference as it was typed, and can read it.
_OPEN_TYPED = r"&#0{0,9}91;|&#x0{0,9}5b;|&lsqb;|&lbrack;"
_CLOSE_TYPED = r"&#0{0,9}93;|&#x0{0,9}5d;|&rsqb;|&rbrack;"
_IN_BRACKETS = re.compile(
    rf"(?:[{_OPEN}]|{_OPEN_TYPED})((?:(?!{_OPEN_TYPED})[^{_OPEN}{_CLOSE}]){{1,60}}?)(?:[{_CLOSE}]|{_CLOSE_TYPED})",
    re.I,
)
_BETWEEN = re.compile(r"[\W_]+")
#: "[Internal note]", "[internal_note]" and "[staff 10:32]" are marks.
_OURS = frozenset({"staff", "internalnote", "internalnotes", "formfield"})


def _is_mark(inner: str) -> bool:
    """ "[client 10.0.0.1]" of a log is none, so digits count there."""
    letters = _BETWEEN.sub("", fold(html.unescape(inner))).lower()
    return letters == "client" or re.sub(r"\d+", "", letters) in _OURS


def without_marks(text: str) -> str:
    return _IN_BRACKETS.sub(lambda m: f"({m[1]})" if _is_mark(m[1]) else m[0], text)


def has_marks(text: str) -> bool:
    return any(_is_mark(m[1]) for m in _IN_BRACKETS.finditer(text))
