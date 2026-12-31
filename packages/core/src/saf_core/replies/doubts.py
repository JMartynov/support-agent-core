"""Doubtful findings: wording that a person must confirm, passage by passage (ADR-013
section 7). Everything that is not listed in ``DOUBTFUL`` is certain and refuses the text; the
levels are fixed here and cannot be configured.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Iterable, Iterator, Mapping
from importlib.resources import files
from itertools import groupby
from types import MappingProxyType
from typing import NamedTuple

from .claimed_actions import LABEL as CLAIMED_ACTION
from .content_rules import RuleHit, rule_hits
from .data_validation import LABEL as DATA_VALIDATION
from .named_risk import LABEL as NAMED_RISK
from .says_ai import LABEL as SAYS_AI
from .text_shape import fold
from .unfit_wording import DELETES_WITH_ARTICLE
from .vpn_advice import TEST as VPN_TEST

#: The reply is in a language without wording rules [proposed].
NOT_CHECKED = "wording_not_checked"
#: Label and what the person is told. An unknown label is certain.
DOUBTFUL: Mapping[str, str] = MappingProxyType(
    {
        "asks_for_credentials": "This passage may ask the customer for login data or for "
        "the data of a card or bank account. It must not hold a password.",
        "unsupported_promise": "This passage may promise something.",
        "names_another_customer": "This passage may name another customer.",
        "mentions_credential": "This passage speaks about login data. It must not hold a password.",
        DATA_VALIDATION: "This passage tells how to skip a check of documents. It must not mean a "
        "certificate, a connection or a sign-in.",
        NOT_CHECKED: "The program cannot check the wording in this language. It would not find a "
        "promise, a password, advice against security or another customer. Confirm it only if you "
        "understand every sentence.",
        CLAIMED_ACTION: "This passage says that we did something, or when we answer. Confirm it "
        "only if you know that it is true.",
        VPN_TEST: "This passage tells the customer to make a test without the VPN. Confirm it only "
        "if that is allowed there and the VPN is used again afterwards.",
        NAMED_RISK: "This passage names a dangerous step or work on the customer's computer, "
        "and the text goes on. Confirm it only if the customer cannot read it as advice "
        "to do that step.",
        SAYS_AI: "This passage says that an AI wrote the reply. You send it: decide whether the "
        "customer should read that.",
        DELETES_WITH_ARTICLE: "This passage tells the customer to delete data, as a cited article "
        "does. Confirm it only if it is right for this customer and there is a backup.",
    }
)
#: More questions than this refuse the text [proposed].
MAX_DOUBTS = 3
#: And so do more places of one question [proposed].
MAX_PLACES = 3
TOO_MANY = "too_many_doubts"
#: The modules that decide what is found and where. A change in any of them is another version.
RULE_MODULES = (
    "access_opened",
    "allowed_wording",
    "article_support",
    "checks",
    "claimed_actions",
    "content_rules",
    "data_validation",
    "doubts",
    "free_offers",
    "german_access_opened",
    "german_credentials",
    "german_named_risk",
    "german_promises",
    "german_protection",
    "german_text",
    "german_unfit",
    "german_wording",
    "harmless_names",
    "internal_articles",
    "language",
    "line_ends",
    "login_state",
    "named_risk",
    "negated_promises",
    "other_customers",
    "password_beside_user",
    "password_warnings",
    "payment_data",
    "placeholders",
    "protection_off",
    "says_ai",
    "supported_skips",
    "text_shape",
    "unfit_wording",
    "vpn_advice",
    "word_runs",
)


def _version() -> str:
    folder = files(__package__ or "saf_core.replies")
    sources = [folder.joinpath(f"{name}.py").read_bytes() for name in RULE_MODULES]
    shared = files("saf_core.guardrails")
    sources += [
        shared.joinpath(f"{name}.py").read_bytes() for name in ("folding", "german_spelling")
    ]
    return hashlib.sha256(b"\0".join(sources)).hexdigest()[:16]


RULES_VERSION = _version()
_WORD = re.compile(r"\S+")


class Finding(NamedTuple):
    """One passage of the exact text: ``text[start:end]``."""

    label: str
    start: int
    end: int


def _origins(text: str) -> tuple[str, list[int]] | None:
    """The text as the rules read it (folded, on one line) and where each character comes from;
    ``None`` when that cannot be told."""
    pairs = [(char, i) for i, original in enumerate(text) for char in fold(original)]
    folded = "".join(char for char, _ in pairs)
    if folded != fold(text):
        return None
    origins: list[int] = []
    for word in _WORD.finditer(folded):
        if origins:
            origins.append(pairs[word.start() - 1][1])  # the one space before the word
        origins += [i for _, i in pairs[word.start() : word.end()]]
    plain = " ".join(_WORD.findall(folded))
    return (plain, origins) if plain == " ".join(folded.split()) else None


def _occurrences(plain: str, part: str) -> Iterator[tuple[int, int]]:
    at = plain.find(part)
    while part and at >= 0:
        yield at, at + len(part)
        at = plain.find(part, at + len(part))


def _spans(text: str, hits: Iterable[RuleHit]) -> Iterator[Finding]:
    """A rule may have read the text without its harmless sentences, so the passage is looked up
    by its words. What cannot be placed marks the whole text."""
    read = _origins(text)
    for label, words in dict.fromkeys(hits):
        plain, origin = read or ("", [])
        places = list(_occurrences(plain, words))
        if not places:
            yield Finding(label, 0, len(text))
        for start, end in places:
            yield Finding(label, origin[start], origin[end - 1] + 1)


def _merged(findings: Iterable[Finding]) -> Iterator[Finding]:
    """Overlapping passages of one rule are one."""
    for label, group in groupby(sorted(findings), key=lambda found: found.label):
        first, *others = group
        start, end = first.start, first.end
        for found in others:
            if found.start >= end:
                yield Finding(label, start, end)
                start = found.start
            end = max(end, found.end)
        yield Finding(label, start, end)


def questions(text: str, findings: Iterable[Finding]) -> tuple[tuple[Finding, ...], ...]:
    """What the person is asked: the same words with the same label are one question, with every
    place where they stand."""
    asked: dict[tuple[str, str], list[Finding]] = {}
    for found in findings:
        words = " ".join(text[found.start : found.end].split())
        asked.setdefault((found.label, words), []).append(found)
    return tuple(tuple(places) for places in asked.values())


def too_many(text: str, findings: Iterable[Finding]) -> bool:
    asked = questions(text, findings)
    return len(asked) > MAX_DOUBTS or any(len(places) > MAX_PLACES for places in asked)


def located(text: str, cited: str, names: Collection[str] = ()) -> tuple[Finding, ...]:
    """The doubtful passages of the exact text, in reading order. ``cited`` and ``names`` are
    folded."""
    hits = [hit for hit in rule_hits(fold(text), cited, names) if hit.label in DOUBTFUL]
    return tuple(sorted(_merged(_spans(text, hits)), key=lambda f: (f.start, f.end, f.label)))
