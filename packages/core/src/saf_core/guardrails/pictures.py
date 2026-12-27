"""Addresses of Markdown pictures in customer text (issue #145).

A program that shows Markdown loads a picture at once, so its address can carry data out. In
reference style the address stands apart from the picture: ``![a][r]`` and ``[r]: address``.

Only an address that a picture of the same text uses is removed. So log lines, ``[INFO]`` and array
indexes stay as they are. The rules are wider than Markdown: a connector may have joined the lines,
and programs differ in what they accept.

Every step is linear on hostile text (issue #58): ``*+`` never gives characters back.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

ADDRESS_REMOVED = "image address removed"
#: Text without a bracket, except an escaped one.
_LABEL = r"((?:[^\[\]\\]|\\[\s\S])*+)"
#: White space; ``>`` begins each line of a quotation.
_GAP = r"[\s>]*+"
#: The second label. After a gap it may instead begin a line "[r]: address" or a log entry.
_SECOND = rf"\[{_LABEL}\]|[\s>]++\[{_LABEL}\](?! ?+:)"
_PICTURE = re.compile(rf"!\[{_LABEL}\](?:{_SECOND})?+")
#: The label after any "]": the text of a picture may itself contain brackets.
_SECOND_LABEL = re.compile(rf"\](?={_SECOND})")
_DEFINITION = re.compile(rf"(?<!\\)\[{_LABEL}\] ?+:{_GAP}(<[^<>\n]*+>|(?!\[)\S++)")
#: Leads to another server: a path of any kind, a character reference, or a scheme.
_REMOTE = re.compile(r"[/\\&]|\A<?[A-Za-z][A-Za-z0-9+.-]{0,30}:(?=[^\s>])")
_SPACES = re.compile(r"[\s>]+")
#: Only spaces and tabs make a blank line. Brackets in a code span, a tag or a comment do not
#: count in Markdown; these begin with a backtick or "<".
_BRACKET = re.compile(r"\\[\s\S]|\n[ \t\r]*+(?=\n)|!?\[|\]|[`<]")
#: Ends at a bracket: another picture may begin there.
_TARGET = re.compile(rf"\({_GAP}(<[^<>\n]*+>|(?:\\\S|[^\s)\[\]])++)")


def marker(alt: str) -> str:
    return f"[image removed: {alt[:60]}]"


def _name(label: str) -> str:
    """Labels are compared without case, and any white space counts as one space."""
    return _SPACES.sub(" ", label).strip().casefold()


def _is_remote(address: str) -> bool:
    return _REMOTE.search(address) is not None


# ------------------------------------------------------------------ reference style


def without_references(text: str) -> str:
    if "![" not in text:
        return text
    defined = {_name(m[1]) for m in _DEFINITION.finditer(text) if _is_remote(m[2])}
    if not defined:
        return text
    marked = _PICTURE.sub(lambda found: _marked(found, defined), text)
    used = _used(text) | _used(marked)  # a marker may have become the label of another picture
    return _DEFINITION.sub(lambda found: _emptied(found, used), marked)


def _marked(found: re.Match[str], defined: set[str]) -> str:
    alt = found[1]
    second = found[2] or found[3]
    if second and _name(second) in defined:
        return marker(alt)
    if _name(alt) in defined:
        return marker(alt) + (found[0][len(f"![{alt}]") :] if second else "")
    return found[0]


def _emptied(found: re.Match[str], used: set[str]) -> str:
    if _name(found[1]) in used and _is_remote(found[2]):
        return found[0].removesuffix(found[2]) + f"[{ADDRESS_REMOVED}]"
    return found[0]


def _used(text: str) -> set[str]:
    """Every label that a picture may use."""
    first = {_name(m[1]) for m in _PICTURE.finditer(text)}
    return first | {_name(m[1] or m[2] or "") for m in _SECOND_LABEL.finditer(text)}


# ------------------------------------------------------------------ address behind the picture


class _Brackets:
    """The open brackets of a paragraph, and which of them may belong to a picture."""

    def __init__(self) -> None:
        self._begin()

    def _begin(self) -> None:
        self._open: list[bool] = []
        self._pictures = 0
        self._closed = False  # a picture was closed
        self._skipped = False

    def read(self, sign: str) -> bool:
        """Whether an address behind the sign may belong to a picture."""
        if sign == "]":
            return self._close()
        if sign in ("`", "<"):
            self._skipped = True
        elif sign in ("[", "!["):
            self._open.append(sign == "![")
            self._pictures += sign == "!["
        elif sign[0] == "\n":  # a blank line ends the paragraph
            self._begin()
        return False

    def _close(self) -> bool:
        """A bracket in a code span or a tag does not count in Markdown, so an open picture
        counts, and a closed one may go on."""
        inside = self._pictures > 0 or (self._closed and self._skipped)
        own = self._open.pop() if self._open else self._closed
        if own:
            self._mark_outer(self._pictures - 1)
        return own or inside

    def _mark_outer(self, pictures: int) -> None:
        if not self._open:
            self._closed, self._pictures = True, 0
            return
        self._pictures = pictures + (not self._open[-1])
        self._open[-1] = True


def without_inline(text: str) -> str:
    """What the pattern of ``prompt_boundary`` does not see: brackets in the text of a picture,
    a long text or address, a title in other quotes."""
    if "![" not in text:
        return text
    kept: list[str] = []
    done = 0
    for start, end in _picture_addresses(text):
        if start >= done:
            kept += [text[done:start], ADDRESS_REMOVED]
            done = end
    return "".join([*kept, text[done:]])


def _picture_addresses(text: str) -> Iterator[tuple[int, int]]:
    brackets = _Brackets()
    for found in _BRACKET.finditer(text):
        target = _TARGET.match(text, found.end()) if brackets.read(found[0]) else None
        if target and _is_remote(target[1]):
            yield target.span(1)
