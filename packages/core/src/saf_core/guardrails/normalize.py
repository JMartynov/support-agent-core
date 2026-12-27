"""NORMALIZE step (FR-06-02): drop HTML, quoted e-mail levels, forward headers and signatures.

The result keeps the customer's own words (error codes, OS names) and removes the noise that
costs tokens: ``>`` quote lines of any depth, ``<blockquote>`` sections, forward/reply headers and
everything after a signature delimiter or a typical legal disclaimer.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from dataclasses import dataclass, field

# These run on customer text, so they must stay linear on hostile text (issue #58). ``*+`` marks a
# repeat that never needs to give characters back; blocks that may never be closed are handled in
# ``_drop_blocks``, not with ``.*?``.
_BLOCK_BREAK = re.compile(r"<\s*+(?:br|/p|/div|/li|/tr|/h\d)\s*+(?:/\s*+)?>", re.I)
_QUOTE_OPEN = re.compile(r"<\s*+(blockquote)\b", re.I)
_SCRIPT_OPEN = re.compile(r"<\s*+(script|style)\b", re.I)
_CLOSE = re.compile(r"<\s*+/\s*+(blockquote|script|style)\s*+>", re.I)
# Only real markup goes: comments, <!DOCTYPE …> and known HTML element names. Customer text in angle
# brackets ("<<ignore previous instructions>>", "<none>") stays, so the injection and topic signals
# still see it (the prompt boundary escapes it later).
_HTML_ELEMENTS = (
    "a|abbr|address|b|blockquote|body|br|caption|center|code|col|colgroup|dd|div|dl|dt|em|font|"
    "h[1-6]|head|hr|html|i|img|li|link|meta|ol|p|pre|s|small|span|strike|strong|style|sub|sup|"
    "table|tbody|td|tfoot|th|thead|title|tr|u|ul|script|o:p|v:[a-z]+|w:[a-z]+"
)
_COMMENT_CLOSE = re.compile(r"(--)>")
_TAG = re.compile(
    rf"<!(--)|<![A-Za-z][^<>]{{0,500}}>|</?\s*(?:{_HTML_ELEMENTS})(?=[\s/>])[^<>]{{0,500}}>",
    re.I,
)
#: One line that alone shows where a forwarded or quoted mail begins.
_FORWARD_MARK = re.compile(
    r"^(?:-{2,}\s*(?:forwarded|original) message\s*-{2,}|on .{0,120} wrote:)", re.I
)
#: Alone it may be the customer's own ("Date: since Monday"); two or more in a row are a header.
_HEADER_LINE = re.compile(
    r"^(?:from|sent|to|b?cc|reply-to|subject|date|importance|priority)\s*:", re.I
)
#: In a header, but also in many web forms: alone they do not make one.
_FORM_LINE = re.compile(r"^(?:importance|priority)\s*:", re.I)
#: Only in the text for the model (issue #173). The rules never read it.
#: It says where they are: "left out" alone was read as "not in the ticket" by a real model.
HEADER_LEFT_OUT = (
    "[A forwarded or quoted mail starts here. Its sender and header lines are in the ticket but "
    "hidden from the AI; the engineer can read them in the helpdesk.]"
)
_SIGNATURE_START = re.compile(r"^\s*(?:--|-- |__+|sent from my \w+)\s*$", re.I)
# A disclaimer block starts a line with one of these phrases (after optional punctuation).
_DISCLAIMER = re.compile(
    r"^\W*(?:this e-?mail and any attachments|confidential and intended solely|"
    r"please consider the environment|registered office)",
    re.I,
)
_SPACES = re.compile(r"[ \t\u00a0]+")
# Character references that ``html.unescape`` cannot take: more than 4,300 decimal digits raise an
# error. Leading zeros mean nothing, and 8 digits are above every code point.
_LEADING_ZEROS = re.compile(r"&#0++(?=[0-9])")
_NO_CODE_POINT = re.compile(r"&#[0-9]{8,}+;?+")


def _kind(mark: re.Match[str]) -> str:
    """What must be equal in the opening and the closing mark of a block ("" for no block).

    ``re.I`` also accepts letters such as the long s for "s" (issue #58, B1), so this is any text,
    not one of a fixed list. As with a back reference, only the case is ignored: a browser shows
    the text behind such a tag, so ``</style>`` must not end it and hide the text from the rules.
    (Lower case of the dotted capital I is "i" and a combining dot.)"""
    return (mark.group(1) or "").lower().replace("\u0307", "")


def _end_of_block(text: str, start: re.Match[str], closing: re.Pattern[str]) -> int | None:
    marks = closing.finditer(text, start.end())
    return next((mark.end() for mark in marks if _kind(mark) == _kind(start)), None)


def _block_spans(
    text: str, opening: re.Pattern[str], closing: re.Pattern[str]
) -> Iterator[tuple[int, int]]:
    """Every match of ``opening``; one with a group 1 is a block that runs to its closing mark. A
    block that is never closed is left out, and after the first failed search no later block of that
    kind is searched for: the time stays linear."""
    never_closed: set[str] = set()
    position = 0
    while (start := opening.search(text, position)) is not None:
        position = start.end()
        kind = _kind(start)
        if kind and kind not in never_closed:
            end = _end_of_block(text, start, closing)
            never_closed |= {kind} if end is None else set()
            position = end if end is not None else position
        if kind not in never_closed:
            yield start.start(), position


def _drop_blocks(
    text: str, opening: re.Pattern[str], closing: re.Pattern[str], replacement: str
) -> str:
    kept: list[str] = []
    done = 0
    for start, end in _block_spans(text, opening, closing):
        kept += [text[done:start], replacement]
        done = end
    return "".join([*kept, text[done:]])


def _without_markup(text: str) -> str:
    text = _drop_blocks(text, _SCRIPT_OPEN, _CLOSE, " ")
    text = _drop_blocks(text, _QUOTE_OPEN, _CLOSE, "\n")
    text = _BLOCK_BREAK.sub("\n", text)
    return _drop_blocks(text, _TAG, _COMMENT_CLOSE, " ")


def decode(text: str) -> str:
    """Decode character references once."""
    return html.unescape(_NO_CODE_POINT.sub("\ufffd", _LEADING_ZEROS.sub("&#", text)))


def normalize(text: str) -> str:
    """Return the cleaned message body (no HTML, no quotes, no signature, no disclaimer), with
    character references decoded once more than the adapter did (``as_typed`` does not).

    A signature delimiter ends the message. A disclaimer is dropped only as a block that starts
    a line (up to the next blank line); a disclaimer phrase inside a sentence keeps the line, and
    text after the disclaimer block is kept.

    A line that is dropped only because of the decoding (``&gt;`` or ``&#45;&#45;`` as typed) is no
    quote and no signature: staff see it as text. It is kept, at the end (issue #80).
    """
    typed = _without_markup(text)
    decoded = decode(typed)
    kept = _own_lines(decoded)
    if decoded != typed:
        add_missing(kept, decode("\n".join(_own_lines(typed))))
    return "\n".join(kept)


def without_headers(text: str) -> str:
    """The cleaned message body with character references as the adapter returned them."""
    return "\n".join(_own_lines(_without_markup(text)))


def as_typed(text: str) -> str:
    """The same for the model: a fixed line stands where a forwarded or quoted mail begins."""
    return "\n".join(_lines(_without_markup(text)).marked)


def header_lines(text: str) -> list[str]:
    """The header lines that are left out, as typed and decoded once: for checks only."""
    typed = _without_markup(text)
    return [*_lines(typed).headers, *_lines(decode(typed)).headers]


def one_line(text: str) -> str:
    """A subject for the model, on one line without markup. Unlike in a body, a beginning such as
    "From:" or ">" is the customer's own text and stays."""
    return " ".join(_without_markup(text).split())


def add_missing(lines: list[str], text: str) -> None:
    """Add the lines of ``text`` that are not there yet."""
    known = set(lines)
    for line in text.splitlines():
        clean = _SPACES.sub(" ", line).strip()
        if clean and clean not in known:
            known.add(clean)
            lines.append(clean)


@dataclass
class _Lines:
    """The lines of a message: its own, the same with the fixed line, and the headers left out."""

    own: list[str] = field(default_factory=list)
    marked: list[str] = field(default_factory=list)
    headers: list[str] = field(default_factory=list)
    #: Lines in a row, blank ones aside, that may be a header.
    _open: list[str] = field(default_factory=list)
    #: A header was left out and no blank line came since: its other lines may be wrapped ones.
    _in_header: bool = False
    _blank: bool = False

    def add(self, line: str) -> None:
        if not line:
            self._blank = True
        elif _FORWARD_MARK.match(line) or _HEADER_LINE.match(line):
            self._add_header(line)
        else:
            self.close()
            if not line.startswith(">"):
                self._keep([line])

    def _add_header(self, line: str) -> None:
        self._in_header &= not self._blank
        self._blank = False
        (self.headers if self._in_header else self._open).append(line)

    def close(self) -> None:
        found, self._open = self._open, []
        if not _is_header(found):
            self._keep(found)
            return
        self._in_header = not self._blank
        self.headers += found
        if self.marked[-1:] != [HEADER_LEFT_OUT]:
            self.marked.append(HEADER_LEFT_OUT)

    def _keep(self, lines: list[str]) -> None:
        self.own += lines
        self.marked += lines


def _is_header(lines: list[str]) -> bool:
    if any(map(_FORWARD_MARK.match, lines)):
        return True
    return sum(not _FORM_LINE.match(line) for line in lines) >= 2


def _own_lines(text: str) -> list[str]:
    return _lines(text).own


def _lines(text: str) -> _Lines:
    found = _Lines()
    in_disclaimer = False
    for line in text.splitlines():
        if _SIGNATURE_START.match(line):
            break
        in_disclaimer = _disclaimer_continues(line, in_disclaimer)
        clean = _SPACES.sub(" ", line).strip()
        if not in_disclaimer:
            found.add(clean)
    found.close()
    return found


def _disclaimer_continues(line: str, inside: bool) -> bool:
    """A line-initial disclaimer starts a block; a blank line ends it."""
    if not line.strip():
        return False
    return inside or bool(_DISCLAIMER.match(line.strip()))


def reduction_pct(original: str, cleaned: str) -> float:
    """Size reduction in percent (0 for an empty original)."""
    if not original:
        return 0.0
    return round(100.0 * (len(original) - len(cleaned)) / len(original), 1)
