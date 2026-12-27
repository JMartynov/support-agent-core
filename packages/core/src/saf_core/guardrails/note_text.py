"""Cleaning of every text that enters an internal note (issue #67).

``replies/checks.py`` reads the draft of a note back: the text after ``DRAFT_HEADING`` is the one
part that a customer may see. So only the note renderer may write that heading. In a summary, a
card or a quoted text it is changed.

A note is plain text. Showing it as text, also ``<`` and ``&``, is the adapter's part
(docs/adapter-interface.md, rule 11; CONF-19 and CONF-20), so those signs stay as they are.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterator

from .pii_strip import mask
from .prompt_boundary import neutralize_markdown_images

DRAFT_HEADING = "Draft reply for staff review (not sent):"
_HEADING = re.compile(r"\s*+".join(map(re.escape, DRAFT_HEADING.split())), re.I)
_PLAIN_HEADING = "Draft reply (not sent):"
#: What HTML would not show as typed: a comment, a tag, a character reference.
_MARKUP = re.compile(
    r"<!--[\s\S]{0,500}?-->|<[A-Za-z/!?][^<>]{0,500}>"
    r"|&(?:#[0-9]{1,20}|#x[0-9a-f]{1,20}|[a-z][a-z0-9]{1,31});?",
    re.I,
)
#: ``[ref:…]`` is how an adapter may anchor the marker of a note in its text: a copied anchor must
#: not give the note another identity.
_ANCHOR = re.compile(r"\[(?=ref:)", re.I)


def clean_note_text(text: str) -> str:
    """Masked, without images, copied anchors and the heading of the draft section."""
    plain = neutralize_markdown_images(mask(text))
    return _without_heading(_ANCHOR.sub("(", plain))


def _without_heading(text: str) -> str:
    """The heading is searched in a copy as a reader of HTML would see it. So markup or an invisible
    sign inside the heading does not hide it, and the text itself keeps every other sign."""
    shown = list(_shown(text))
    kept: list[str] = []
    done = 0
    for found in _HEADING.finditer("".join(char for char, _, _ in shown)):
        kept += [text[done : shown[found.start()][1]], _PLAIN_HEADING]
        done = shown[found.end() - 1][2]
    return "".join([*kept, text[done:]])


def _shown(text: str) -> Iterator[tuple[str, int, int]]:
    """Every visible character with the start and end of its source in ``text``."""
    done = 0
    for part in _MARKUP.finditer(text):
        yield from _visible(text, done, part.start())
        done = part.end()
        if part.group().startswith("&"):
            for char in filter(_is_visible, html.unescape(part.group())):
                yield char, part.start(), done
    yield from _visible(text, done, len(text))


def _visible(text: str, start: int, end: int) -> Iterator[tuple[str, int, int]]:
    return ((text[i], i, i + 1) for i in range(start, end) if _is_visible(text[i]))


def _is_visible(char: str) -> bool:
    return char.isspace() or unicodedata.category(char) not in ("Cc", "Cf", "Cs")
