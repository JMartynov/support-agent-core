"""When a cited article supports a passage about login data, a protection or a command: only when
the whole sentence of the reply stands in the article. Comparing the matched words alone let "turn
off certificate validation" pass, because an article warned "do not turn off certificate
validation".
"""

from __future__ import annotations

import re
from collections.abc import Iterator

_ITEM = re.compile(r"\s{0,20}(?:[-*\u2022]|\d{1,2}[.)])\s")
#: Not after "e.g." or a lone dot ("rm -rf . inside"), and not before a small letter.
_SENTENCE_END = re.compile(r"(?<=[\w\"')\]][.!?])(?<!\be\.g\.)(?<!\bi\.e\.)\s(?=[^a-z])")
_FINISHED = re.compile(r"[.!?][\"')]?$")
_QUOTES = re.compile("[\"'`\u2018\u2019\u201c\u201d\u201e\u00ab\u00bb]")
#: What follows such words is given as a bad example.
DISOWNS = re.compile(
    r"\b(?:never|not|cannot|\w{2,8}n't|wrong|avoid|mistakes?|myths?|unsafe|insecure|bad|risky|harmful"
    r"|danger\w{0,5}|fraud\w{0,5}|phishing|scam\w{0,3}|attackers?|forbidden|instead of"
    # German (issue #199), folded and with "ae" for the umlaut
    r"|nie|niemals|nicht|kein\w{0,2}|falsch\w{0,2}|fehler|vermeiden?|unsicher\w{0,2}|riskant\w{0,2}"
    r"|gefa(?:e)?hr\w{0,8}|betru(?:e)?g\w{0,4}|angreifer\w?|verboten\w{0,2}|anstatt|statt|irrtum)\b",
    re.I,
)
_SHORT = 6  # words of a sentence such as "Never do this."


def _paragraphs(text: str) -> Iterator[tuple[str, bool]]:
    """Paragraphs and list items on one line each, and whether it is a list item."""
    lines: list[str] = []
    is_item = False
    for line in [*text.split("\n"), ""]:
        item = _ITEM.match(line)
        ends = item is not None or not line.strip()
        if ends and lines:
            yield " ".join(" ".join(lines).split()), is_item
        if ends:
            lines, is_item = [], item is not None
        lines += line[item.end() :].split() if item else line.split()


def _sentences(text: str) -> Iterator[str]:
    """The sentences that mean the same when they stand alone: nothing under a heading that disowns
    it, and no item of a list whose lead does or is unfinished ("Only in a test lab:")."""
    under_warning = list_is_cut = False
    for paragraph, is_item in _paragraphs(text):
        hidden = list_is_cut or under_warning
        if not is_item:
            heading = _FINISHED.search(paragraph) is None
            warns = DISOWNS.search(paragraph) is not None
            under_warning = warns if heading else under_warning
            list_is_cut = heading or warns
            # A heading itself is read: it may be a short warning about the sentence before.
            hidden = under_warning and not heading
        if not hidden:
            yield from _SENTENCE_END.split(paragraph)


def _exact(sentence: str) -> str:
    """For commands: a quote or a capital letter may change what is deleted."""
    return " ".join(sentence.split())


def _key(sentence: str) -> str:
    return " ".join(_QUOTES.sub("", sentence).lower().split()).rstrip(".!")


def stated_sentences(article: str) -> list[str]:
    """The article's sentences, without one that stands after a warning, or before a short one such
    as "Never do this."."""
    items = ["", *_sentences(article), ""]
    around = zip(items, items[1:], items[2:], strict=False)
    return [s for before, s, after in around if not is_warned(before, after)]


def is_warned(before: str, after: str) -> bool:
    short = len(after.split()) <= _SHORT
    return bool(DISOWNS.search(before) or (short and DISOWNS.search(after)))


def supported_spans(
    read: str, text: str, article: str, *, exact: bool = False
) -> list[tuple[int, int]]:
    """Where in ``read`` (the reply on one line, perhaps without its harmless sentences) whole
    sentences of the article stand."""
    key = _exact if exact else _key
    stated = {key(s) for s in stated_sentences(article)}
    spans, at = [], 0
    for sentence in _sentences(text) if stated else ():
        start = read.find(sentence, at)
        if start < 0:
            continue
        at = start + len(sentence)
        if key(sentence) in stated:
            spans.append((start, at))
    return spans
