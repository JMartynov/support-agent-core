"""The text the deterministic rules read (issue #58).

Adapters cut a ticket to a size cap (``trim_bundle``). A model and a tool result get the cut text;
the rules read the whole one, so filler before a request cannot hide it from a person.
"""

from __future__ import annotations

import itertools
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

from saf_adapter_sdk import CanonicalTicketBundle
from saf_adapter_sdk.trimming import TRUNCATION_MARKER

from .decoding import rule_text
from .pii_strip import strip_pii
from .prompt_boundary import detect_prompt_injection
from .text_rules import MAX_CHARS, TEXT_RULE_LIMIT, TICKET_INCOMPLETE

#: The start of the marker that ``trim_bundle`` leaves in a cut text.
_CUT = TRUNCATION_MARKER.partition("{")[0]
#: Enough of a field's value to see whether its name makes it a secret.
_LABELLED_CHARS = 200
_IN_BRACKETS = re.compile(r"\([^()]*\)")
_NAME_BREAK = re.compile(r"[\W_]+|(?<=[a-z])(?=[A-Z])")
_LETTERS = re.compile(r"[^\W\d_]+")
#: Whole words in the name of a form field that holds a secret, English and German.
_FIELD_WORDS = (
    "passwords passwörter passwd pwd pw kennwörter passcode passcodes passkey pin pins pincode "
    "puk tan otp cvv cvc secret secrets token tokens credential credentials apikey apikeys "
    "geheimnis geheimzahl geheimcode zugangsdaten zugangscode sicherheitscode zugriffsschlüssel"
)
_SECRET_WORDS = frozenset(_FIELD_WORDS.split())
#: German writes compounds in one word: "WLAN-Passwort", "Kundenkennwort".
_SECRET_ENDS = ("password", "passphrase", "passwort", "kennwort")
#: "Key" and "code" alone say nothing: "Key account", "Postal code".
_SECRET_PAIRS = frozenset(
    [(first, key) for first in ("api", "access", "private", "secret") for key in ("key", "keys")]
    + [(first, "code") for first in ("access", "security", "verification")]
    + [("api", "schlüssel"), ("privater", "schlüssel"), ("geheimer", "schlüssel")]
)


def has_cut_text(texts: Iterable[str]) -> bool:
    return any(_CUT in text for text in texts)


def _is_cut(bundle: CanonicalTicketBundle) -> bool:
    texts = (bundle.subject, *(entry.body for entry in bundle.entries))
    return bundle.older_entries_omitted > 0 or has_cut_text(texts)


def is_source_incomplete(bundle: CanonicalTicketBundle) -> bool:
    """Text is missing that the connector never read, so not even the whole copy has it. The mark
    counts in either copy: a connector may have set it after trimming."""
    whole = bundle.untrimmed or bundle
    is_marked = bundle.is_source_incomplete or whole.is_source_incomplete
    return is_marked or whole.older_entries_omitted > 0


def _is_too_long(whole: CanonicalTicketBundle) -> bool:
    texts = [whole.subject, *(e.body for e in whole.entries), *whole.custom_fields.values()]
    return sum(map(len, texts)) > MAX_CHARS


def for_rules(bundle: CanonicalTicketBundle) -> tuple[CanonicalTicketBundle, str | None]:
    """The whole ticket, and why the rules do not see everything (``None``: they do). The caller
    then lets a person decide.

    ``ticket_incomplete``: the connector could not read all of it from the helpdesk.
    ``text_rule_limit``: the adapter cut the ticket without keeping the whole one, or it has more
    than ``MAX_CHARS``."""
    if bundle.untrimmed is None and _is_cut(bundle):
        return bundle, TICKET_INCOMPLETE if bundle.is_source_incomplete else TEXT_RULE_LIMIT
    whole = bundle.untrimmed or bundle
    gap = TICKET_INCOMPLETE if is_source_incomplete(bundle) else None
    if _is_too_long(whole):
        return bundle, gap or TEXT_RULE_LIMIT
    return whole, gap


@dataclass(frozen=True)
class FieldSignals:
    """What the custom fields of a ticket say (issue #171). The caller looks for stop topics in
    ``text``. It is no part of the customer's text: staff can fill in fields too."""

    #: The values, masked as in a message. A secret that only the field's name shows is still in it,
    #: so it is for the rules only.
    text: str = field(default="", repr=False)
    redactions: tuple[str, ...] = ()
    prompt_injection: bool = False


def _label(name: str) -> str:
    """``admin_password*`` and ``Password (admin):`` as somebody would write it in a message."""
    return _NAME_BREAK.sub(" ", _IN_BRACKETS.sub(" ", name)).strip()


def _one_field(name: str, value: str) -> FieldSignals:
    """The value as written and as the rules read a message: a field has no quotes and no
    signature, so nothing in it may be dropped."""
    decoded = rule_text(value)
    read = value if decoded == value else f"{value}\n{decoded}"
    masked = strip_pii(read)
    # The name comes from the helpdesk's configuration. It is no text to search ("Refund reason" is
    # no request), but "Password" says what its value is.
    labelled = strip_pii(f"{_label(name)}: {value.strip()[:_LABELLED_CHARS]}")
    return FieldSignals(
        text=masked.text,
        redactions=(*masked.kinds, *labelled.kinds),
        prompt_injection=any(detect_prompt_injection(t) for t in {read, masked.text}),
    )


def names_a_secret(*names: str) -> bool:
    """Whether a field with one of these names holds a secret: "Password", "adminPassword". The
    value does not count: nobody can tell a weak password from another word."""
    return any(_is_secret_name(name) for name in names)


def _is_secret_name(name: str) -> bool:
    parted = _NAME_BREAK.sub(" ", unicodedata.normalize("NFKC", name))
    words = _LETTERS.findall(parted.casefold())
    if any(word in _SECRET_WORDS or word.endswith(_SECRET_ENDS) for word in words):
        return True
    return any(pair in _SECRET_PAIRS for pair in itertools.pairwise(words))


def field_signals(bundle: CanonicalTicketBundle) -> FieldSignals:
    """Nothing for a ticket that is too long for the rules: a person gets it anyway, and nobody
    should wait for its fields. ``trim_bundle`` does not shorten them."""
    whole = bundle.untrimmed or bundle
    if _is_too_long(whole):
        return FieldSignals()
    found = [_one_field(name, value) for name, value in whole.custom_fields.items() if value]
    return FieldSignals(
        text="\n".join(f.text for f in found),
        redactions=tuple(dict.fromkeys(kind for f in found for kind in f.redactions)),
        prompt_injection=any(f.prompt_injection for f in found),
    )
