"""Who wrote what: only the program may say so.

The model reads a ticket as one text in which each message begins with a mark such as ``[staff]``. A
customer can type the same mark. In what people wrote, a mark gets round brackets: ``(staff)``. The
words stay, but the line no longer looks like a message of somebody else.
"""

from __future__ import annotations

import re
import unicodedata

from ..replies.text_shape import fold

_OPEN = "[\uff3b\u3010\u3014\u27e6\u2772"
_CLOSE = "]\uff3d\u3011\u3015\u27e7\u2773"
_IN_BRACKETS = re.compile(
    rf"[{re.escape(_OPEN)}]([^\n{re.escape(_OPEN + _CLOSE)}]{{1,60}})[{re.escape(_CLOSE)}]"
)
#: Letters only: "[Internal note]" and "[internal_note]" are the same mark.
_MARKS = frozenset({"client", "staff", "internalnote", "formfield"})


def _is_mark(inner: str) -> bool:
    letters = (c for c in fold(inner) if unicodedata.category(c)[0] == "L")
    return "".join(letters).lower() in _MARKS


def without_marks(text: str) -> str:
    return _IN_BRACKETS.sub(lambda m: f"({m[1]})" if _is_mark(m[1]) else m[0], text)


def has_marks(text: str) -> bool:
    return any(_is_mark(m[1]) for m in _IN_BRACKETS.finditer(text))
