"""PII and secret masking before text reaches an LLM or a log line (FR-06-02, ADR-010).

Masks: MongoDB URI credentials, private keys, payment card numbers (Luhn-checked), IBANs (check
digits), phone numbers, API tokens and e-mail addresses. Masking is deliberately greedy: a false
positive costs a few characters of context, a false negative leaks a secret.

The rules run on every customer text, so each must stay linear on hostile text (issue #58): a run
of characters is read once, not again from every position in it. No length limit is used for that,
since a longer secret would then pass unmasked.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from itertools import chain

from .card_codes import mask_cards, mask_codes
from .email_address import mask_emails
from .iban import mask_ibans
from .national_phones import mask_national_phones
from .number_gaps import with_plain_gaps
from .split_numbers import find_card, find_phone, mask_split

_DASHES = "-" * 5
# Credentials run up to the LAST "@" of the URI, so passwords containing "/" or "@" are masked too
# (over-masking a rare "@" in the query string is the safe direction).
_MONGODB_SCHEME = re.compile(r"mongodb(?:\+srv)?://", re.I)
_WORD = re.compile(r"\S++")
_DIGIT = re.compile(r"[0-9]")
_PEM_BEGIN = _DASHES + "BEGIN [A-Z ]*PRIVATE KEY" + _DASHES
_PEM_END = _DASHES + "END [A-Z ]*PRIVATE KEY" + _DASHES
_PEM_BLOCK = re.compile(f"{_PEM_BEGIN}.*?(?:{_PEM_END}|\\Z)", re.S)
# A key pasted without PEM dashes: "BEGIN PRIVATE KEY <material> [END PRIVATE KEY]". The whole
# block goes: every following run of key-like characters (any number of lines) and an END marker.
_BARE_BEGIN = re.compile(r"BEGIN [A-Z ]*+", re.I)
_KEY_LABEL = re.compile(r"PRIVATE KEY", re.I)
_BARE_MATERIAL = re.compile(
    r"(?:[\s-]++[A-Za-z0-9+/=_]{4,}+)*+(?:[\s-]+END [A-Z ]*PRIVATE KEY)?-*", re.I
)
_TOKEN = re.compile(
    r"(?:\b(?:sk|pk|rk)-(?:ant-)?[A-Za-z0-9_-]{8,}"
    r"|\bpat-[a-z]{2}\d-[A-Za-z0-9-]{8,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{16,}"
    r"|\bxox[abpr]-[A-Za-z0-9-]{8,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bAIza[0-9A-Za-z_-]{20,}"
    r"|\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r"|(?i:\bbearer\s+)[A-Za-z0-9._~+/-]{12,}=*"
    r"|(?i:\b(?:api[_-]?key|access[_-]?token|secret|password|passwd)\s*[:=]\s*)\S{4,})"
)
#: A run of token characters that no JWT can start in, because ".<payload>.<signature>" is missing.
_NOT_A_JWT = re.compile(
    r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]++(?!\.[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,})"
)
_CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
#: A card before its expiry date, "4111 1111 1111 1111 12/27": read alone, without the date.
_CARD_AND_EXPIRY = re.compile(
    r"(?<![\d.-])(?:\d{4}([ -]?)\d{4}\1\d{4}\1\d{4}|\d{4}([ -]?)\d{6}\2\d{5})"
    r"(?=[ ,;|/-]{1,3}(?:0[1-9]|1[0-2]) ?[/-] ?(?:20)?\d\d(?![\d/-]\d|\d))"
)
_PHONE = re.compile(
    r"(?<![\w+])(?:\+\d(?:[ ().-]{0,2}\d){7,14}|\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4})(?![\w])"
)


def _luhn_ok(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def _card(match: re.Match[str]) -> str:
    digits = re.sub(r"\D", "", match.group(0))
    return "[REDACTED:CARD]" if 13 <= len(digits) <= 19 and _luhn_ok(digits) else match.group(0)


def _mask_uri(match: re.Match[str]) -> str:
    """Everything from the scheme to the last "@" of the word."""
    word = match.group(0)
    scheme = _MONGODB_SCHEME.search(word)
    end = word.rfind("@")
    if scheme is None or end < scheme.end():
        return word
    return f"{word[: scheme.end()]}[REDACTED:MONGODB_URI]{word[end:]}"


def _mask_uris(text: str) -> str:
    return _WORD.sub(_mask_uri, text) if "://" in text else text


def _mask_bare_keys(text: str) -> str:
    """From the first "BEGIN" of a run of letters and spaces, through its last "PRIVATE KEY" and
    the key material behind it."""
    kept: list[str] = []
    done = position = 0
    while (begin := _BARE_BEGIN.search(text, position)) is not None:
        position = begin.end()
        labels = [m.end() for m in _KEY_LABEL.finditer(text, begin.start() + 6, position)]
        if not labels:
            continue
        material = _BARE_MATERIAL.match(text, labels[-1])
        assert material is not None  # every part is optional
        kept += [text[done : begin.start()], "[REDACTED:PRIVATE_KEY]"]
        done = position = material.end()
    return "".join([*kept, text[done:]])


def _mask_tokens(text: str) -> str:
    """The token pattern would read the rest of a run again for every "eyJ" in it. A JWT cannot
    start in a run without the two other parts, so "eyJ" is hidden there (same length)."""
    probe = _NOT_A_JWT.sub(lambda m: m.group(0).replace("eyJ", "eyj"), text)
    kept: list[str] = []
    done = 0
    for match in _TOKEN.finditer(probe):
        kept += [text[done : match.start()], "[REDACTED:TOKEN]"]
        done = match.end()
    return "".join([*kept, text[done:]])


@dataclass(frozen=True)
class Redaction:
    text: str
    kinds: tuple[str, ...]  # e.g. ("MONGODB_URI", "PHONE"); no values


_RULES: tuple[tuple[str, Callable[[str], str]], ...] = (
    ("PRIVATE_KEY", partial(_PEM_BLOCK.sub, "[REDACTED:PRIVATE_KEY]")),
    ("PRIVATE_KEY", _mask_bare_keys),
    ("MONGODB_URI", _mask_uris),
    ("TOKEN", _mask_tokens),
    ("EMAIL", mask_emails),
    # Before the card: digits inside an IBAN can have the check sum of a card.
    ("IBAN", mask_ibans),
    # The exact shapes first: the loose rule can begin at the digits before a card.
    ("CARD", mask_cards(_luhn_ok)),
    ("CARD", partial(_CARD.sub, _card)),
    ("CARD", partial(_CARD_AND_EXPIRY.sub, _card)),
    ("PHONE", mask_national_phones),
    # Numbers split by a line break. The split phone number comes before the whole one, which would
    # mask the first line only.
    ("CARD", partial(mask_split, marker="[REDACTED:CARD]", find=find_card(_luhn_ok))),
    ("PHONE", partial(mask_split, marker="[REDACTED:PHONE]", find=find_phone(_PHONE))),
    ("PHONE", partial(_PHONE.sub, "[REDACTED:PHONE]")),
)
KINDS = (*dict.fromkeys(kind for kind, _ in _RULES), "CARD_CODE")
#: A masked number can uncover the one right next to it ("<phone> <card>"). Without another round
#: the result would change when a text is masked again later. The limit keeps the time linear.
_ROUNDS = 4


def strip_pii(text: str) -> Redaction:
    """Mask every secret or contact detail; returns the masked text and the kinds found."""
    found = _with_gaps(text)
    # The security number of a card comes last, when every whole number is masked. Earlier, it could
    # be the beginning of the next card or phone number, whose rest would then stay. Without it, a
    # phone number can stand alone in its line and be found, so there is another round.
    for _ in range(_ROUNDS):
        plain = with_plain_gaps(found.text)
        without = mask_codes(plain)
        if without == plain:
            break
        more = _with_gaps(without)
        found = Redaction(more.text, _kinds(found.kinds, ("CARD_CODE",), more.kinds))
    return found


def _with_gaps(text: str) -> Redaction:
    found = _masked(text)
    # One after the other, not either or: what is hidden as written stays hidden.
    more = _masked(with_plain_gaps(found.text))
    if len(_DIGIT.findall(more.text)) == len(_DIGIT.findall(found.text)):
        return found  # and the gaps stay as they were written
    return Redaction(more.text, _kinds(found.kinds, more.kinds))


def _kinds(*found: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(chain.from_iterable(found)))


def _masked(text: str) -> Redaction:
    kinds: list[str] = []
    for _ in range(_ROUNDS):
        before = text
        text = _one_round(text, kinds)
        if text == before:
            break
    return Redaction(text, tuple(kinds))


def _one_round(text: str, kinds: list[str]) -> str:
    for kind, apply in _RULES:
        masked = apply(text)
        if masked != text and kind not in kinds:
            kinds.append(kind)
        text = masked
    return text


def mask(text: str) -> str:
    return strip_pii(text).text
