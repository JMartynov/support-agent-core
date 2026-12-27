"""The one way to read a text that was shortened before it was masked (issue #147).

A cut can fall inside a card number or an address. The rest no longer has the shape that the masking
knows, so it would be shown. Therefore the whole text is masked first and shortened afterwards.

A text that is masked already may be shortened anywhere: no part of a value is left in it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from saf_adapter_sdk import CanonicalTicketBundle, CanonicalTimelineEntry
from saf_adapter_sdk.trimming import TRUNCATION_MARKER

from .decoding import rule_text, shown
from .normalize import as_typed, normalize, without_headers
from .pii_strip import KINDS, mask

#: When the whole text is not known, its end is left out after masking. Longer than every value
#: that the masking recognises only when it is complete: card, IBAN, phone number, address.
UNSURE_CHARS = 500
#: So much of the whole text is masked, or twice the cut text. A cut ticket has about 8,000
#: characters, and a tool reads each message several times until its answer fits.
READ_CHARS = 20_000
_START, _, _END = TRUNCATION_MARKER.partition("{n}")
_MARKER = re.compile(r" ?\[TRUNCATED: (?:at least )?(\d{1,12}) bytes omitted\]\s*+\Z")
_AT_LEAST = f" {_START}at least {{n}}{_END}"
_PART_OF_MARK = re.compile(r"\[[A-Z]{0,9}(?::[A-Z_]{0,20})?\Z")


@dataclass(frozen=True)
class Reader:
    """How a text is cleaned, and how it is masked. A text that was not cut is only cleaned here:
    its caller masks it together with the rest of the ticket."""

    clean: Callable[[str], str]
    mask: Callable[[str], str] = mask
    #: Cleans without moving a line. ``clean`` may add decoded lines behind the end of the text.
    in_order: Callable[[str], str] = without_headers

    def masked(self, text: str) -> str:
        return self.mask(self.clean(text))


def _shown(text: str) -> str:
    return shown(text).text


#: For the model: character references stay as the customer typed them.
TYPED = Reader(as_typed, _shown, as_typed)
#: For the rules and for the evidence.
RULES = Reader(rule_text)
PLAIN = Reader(normalize)


def read_body(bundle: CanonicalTicketBundle, entry: CanonicalTimelineEntry, reader: Reader) -> str:
    whole = bundle.untrimmed.entries if bundle.untrimmed else ()
    same = (e.body for e in whole if e.entry_id == entry.entry_id)
    return read_cut(entry.body, next(same, None), reader)


def read_subject(bundle: CanonicalTicketBundle, reader: Reader) -> str:
    whole = bundle.untrimmed.subject if bundle.untrimmed else None
    return read_cut(bundle.subject, whole, reader)


def read_cut(text: str, whole: str | None, reader: Reader) -> str:
    """``text`` as the reader gives it. If it was cut: the beginning of the masked whole text."""
    marker = _MARKER.search(text)
    if whole is not None and whole != text:
        return _beginning(whole, text[: marker.start()] if marker else text, reader)
    if marker is None:
        return reader.clean(text)
    return without_end(text[: marker.start()], reader) + _AT_LEAST.format(n=marker[1])


def without_end(text: str, reader: Reader) -> str:
    """For a text that ends in the middle, when nobody knows the rest."""
    known = _tidy(_shown(reader.in_order(text))[:-UNSURE_CHARS])
    return known if reader.clean is reader.in_order else reader.masked(known)


def read_excerpt(text: str, full: bool) -> str:
    """The masked excerpt of a ticket list. One of full length may end in the middle of a value."""
    return without_end(text, TYPED) if full else TYPED.mask(read_cut(text, None, TYPED))


def kinds_in(text: str) -> tuple[str, ...]:
    """The kinds of values that were masked before the text was cut. Only known kinds: a customer
    can write "[REDACTED:name]" too, and the kinds go into the audit trail."""
    return tuple(k for k in KINDS if f"[REDACTED:{k}]" in text) if _START in text else ()


def _beginning(whole: str, room: str, reader: Reader) -> str:
    """As much of the masked whole text as had room before: characters and bytes."""
    read = max(READ_CHARS, 2 * len(room))
    more = len(whole[read:].encode())
    if more or _MARKER.search(whole):
        text, marker = without_end(whole[:read], reader), _AT_LEAST
    else:
        text, marker = reader.masked(whole), f" {TRUNCATION_MARKER}"
    kept = text[: len(room)].encode()[: len(room.encode())].decode(errors="ignore")
    if kept == text and marker != _AT_LEAST:
        return text
    kept = _tidy(kept)
    return kept + marker.format(n=len(text.encode()) - len(kept.encode()) + more)


def _tidy(cut: str) -> str:
    """Without half a "[REDACTED:...]" at the end."""
    return _PART_OF_MARK.sub("", cut)
