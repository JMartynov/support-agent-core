"""The linear rewrites give the same results as the expressions they replaced.

The former expressions are kept here as the reference and compared on many short random texts made
of the fragments the rules look for. (The former ones are only slow on long texts.)
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterator

import pytest
from saf_core.guardrails import grounding, normalize, pii_strip, prompt_boundary
from saf_core.guardrails.email_address import mask_emails
from saf_core.guardrails.sla_math import DEFAULT_FIELD_PATTERNS
from saf_core.llm_router import prompt_layout
from saf_core.memory import trust
from saf_core.reliability import audit_trail

_I, _S = re.I, re.S
_DASHES = "-" * 5
_KEY = "PRIVATE" + " KEY"
_OLD_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_OLD_URI = re.compile(r"(mongodb(?:\+srv)?://)\S*@", _I)
_OLD_BARE = re.compile(
    rf"BEGIN [A-Z ]*{_KEY}(?:[\s-]+[A-Za-z0-9+/=_]{{4,}})*(?:[\s-]+END [A-Z ]*{_KEY})?-*", _I
)
_OLD_SCRIPT = re.compile(r"<\s*(script|style)\b.*?<\s*/\s*\1\s*>", _I | _S)
_OLD_QUOTE = re.compile(r"<\s*blockquote\b.*?<\s*/\s*blockquote\s*>", _I | _S)
_OLD_TAG = re.compile(
    rf"<!--.*?-->|<![A-Za-z][^<>]{{0,500}}>|</?\s*(?:{normalize._HTML_ELEMENTS})(?=[\s/>])"
    r"[^<>]{0,500}>",
    _I | _S,
)
_OLD_AMOUNT = re.compile(
    r"(?:[$€£]\s?\d[\d,]*(?:\.\d+)?|\b(?:USD|EUR|GBP)\s?\d[\d,]*(?:\.\d+)?"
    r"|\b\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|dollars?|euros?|pounds?)\b)",
    _I,
)
_KINDS = dict(grounding._KINDS_AND_PATTERNS)
_AUDIT = dict(audit_trail._PATTERNS)

#: per rule: fragments, former result, present result
Rule = tuple[tuple[str, ...], Callable[[str], object], Callable[[str], object]]


def _found(pattern: re.Pattern[str]) -> Callable[[str], object]:
    return lambda text: [m.group(0) for m in pattern.finditer(text)]


def _first(pattern: str) -> Callable[[str], object]:
    def search(text: str) -> object:
        match = re.search(pattern, text, _I)
        return match and match.group(0)

    return search


def _any(pattern: re.Pattern[str]) -> Callable[[str], object]:
    return lambda text: pattern.search(text) is not None


def _former_tokens(text: str) -> str:
    return pii_strip._TOKEN.sub("[REDACTED:TOKEN]", text)


_CODE = ("AB", "C", "A1", "-", "-", "-", "12", "3", "7", "x", "_", " ", ".")
_TOKENS = (
    *("eyJ", "eyJ", "a" * 8, "b" * 8, "Z9", ".", ".", "-", "_", " ", "sk-", "ghp_", "c" * 16),
    *("secret=", "bearer ", "/", "\u00e9", "password:"),
)
_MAIL = ("a", "b.c", "@", "@", ".", ".de", ".org", "x.y", " ", "-", "%", "\u00e9", "_")
#: Letters outside A-Z are found on purpose (test_issue209_email_scripts.py).
_PLAIN_MAIL = tuple("\u20ac" if part == "\u00e9" else part for part in _MAIL)
RULES: dict[str, Rule] = {
    "e-mail": (
        _PLAIN_MAIL,
        lambda t: _OLD_EMAIL.sub("[REDACTED:EMAIL]", t),
        mask_emails,
    ),
    "uri": (
        ("mongodb://", "MongoDB+SRV://", "u", ":", "p", "@", "@", "/", " ", "\n", "h.test"),
        lambda t: _OLD_URI.sub(r"\1[REDACTED:MONGODB_URI]@", t),
        pii_strip._mask_uris,
    ),
    "bare key": (
        ("BEGIN ", "begin ", "RSA ", _KEY, _KEY, "x", " ", "\n", "-", "abcd", "END ", "+/=1"),
        lambda t: _OLD_BARE.sub("[REDACTED:PRIVATE_KEY]", t),
        pii_strip._mask_bare_keys,
    ),
    "tokens": (_TOKENS, _former_tokens, pii_strip._mask_tokens),
    "script": (
        (
            *("<script", "< Style", ">", "</script>", "< / STYLE >", "x", "\n", "<b>", "</", "<"),
            *("<\u017fcript>", "</\u017fcript>", "<\u017ftyle>", "</\u017fTYLE>", "<scr\u0131pt>"),
            *("</scr\u0131pt>", "<scr\u0130pt>", "</scr\u0130pt>"),
        ),
        lambda t: _OLD_SCRIPT.sub(" ", t),
        lambda t: normalize._drop_blocks(t, normalize._SCRIPT_OPEN, normalize._CLOSE, " "),
    ),
    "quote": (
        ("<blockquote", " ", ">", "</blockquote>", "< / blockquote >", "x", "\n", "<", "/"),
        lambda t: _OLD_QUOTE.sub("\n", t),
        lambda t: normalize._drop_blocks(t, normalize._QUOTE_OPEN, normalize._CLOSE, "\n"),
    ),
    "tags": (
        (
            *("<!--", "-->", "--", ">", "<!DOCTYPE", "<p", "</div", "<none>", " ", "x", "<", "/"),
            *("<d\u0131v>", "<\u017fpan>", "</l\u0130>"),
        ),
        lambda t: _OLD_TAG.sub(" ", t),
        lambda t: normalize._drop_blocks(t, normalize._TAG, normalize._COMMENT_CLOSE, " "),
    ),
    "line breaks": (
        ("<", "br", "/p", "/", " ", ">", "x", "\n", "/h1"),
        _found(re.compile(r"<\s*(?:br|/p|/div|/li|/tr|/h\d)\s*/?\s*>", _I)),
        _found(normalize._BLOCK_BREAK),
    ),
    "images": (
        ("![", "a", "](", "]", "(", " ", "u", '"', '"', ")", ")", "\n"),
        _found(re.compile(r"!\[([^\]]{0,200})\]\(\s*[^)\s]{1,2000}(?:\s+\"[^\"]*\")?\s*\)")),
        _found(prompt_boundary._MD_IMAGE),
    ),
    "codes": (
        _CODE,
        _found(re.compile(r"\b[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)*-\d+\b")),
        _found(_KINDS["error_code"]),
    ),
    "field error_id": (
        _CODE,
        _first(r"(?-i:\b[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)*-\d+\b)"),
        _first(DEFAULT_FIELD_PATTERNS["error_id"]),
    ),
    "field error_code": (
        (*_CODE, "AB_CD"),
        _first(r"(?-i:\b[A-Z][A-Z0-9_]+(?:-[A-Z0-9]+)*-\d+\b|\b[A-Z]{2,}_[A-Z_]{2,}\b)"),
        _first(DEFAULT_FIELD_PATTERNS["error_code"]),
    ),
    "field client_version": (
        ("version", "client", "v", " ", "\n", "x", "-", "1", "23", ".", ".", ".4", "beta", ":"),
        _first(r"\b(?:version|client|v)\s*[\w.-]*\d+\.\d+[\w.-]*"),
        _first(DEFAULT_FIELD_PATTERNS["client_version"]),
    ),
    "prompt e-mail": (
        _MAIL,
        # The one difference: a last part with letters outside A-Z is found, too.
        _any(
            re.compile(
                r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\."
                r"(?:[A-Za-z]{2,}\b|(?=[A-Za-z]*[^\W\d_A-Za-z])[^\W\d_]{2,}(?![A-Za-z0-9_]))"
            )
        ),
        _any(prompt_layout._EMAIL),
    ),
    "audit e-mail": (_PLAIN_MAIL, _any(_OLD_EMAIL), _any(_AUDIT["email"])),
    "audit jwt": (
        _TOKENS,
        _any(re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
        _any(_AUDIT["jwt"]),
    ),
    "audit api token": (
        ("pat", "sk", "xoxb", "-", "_", "-", "a" * 9, "b" * 9, "1", " ", ".", "x", "\u00e9"),
        _any(
            re.compile(
                r"(?<![A-Za-z0-9])(?:pat|sk|pk|rk|ghp|gho|ghs|ghu|xox[abprs])[-_]"
                r"(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{16,}"
            )
        ),
        _any(_AUDIT["api_token"]),
    ),
}


def _texts(fragments: tuple[str, ...], name: str) -> Iterator[str]:
    rng = random.Random(name)  # noqa: S311 - repeatable test data
    for _ in range(20_000):
        yield "".join(rng.choices(fragments, k=rng.randint(1, 14)))


@pytest.mark.parametrize("name", RULES)
def test_same_result_as_the_former_expression(name: str) -> None:
    fragments, former, present = RULES[name]
    hits = 0
    for text in _texts(fragments, name):
        expected = former(text)
        assert present(text) == expected, repr(text)
        hits += expected not in (text, [], None, False)
    assert hits > 100, "the fragments hardly ever form a match: the comparison says nothing"


def test_every_amount_of_the_former_expression_is_still_found() -> None:
    """Amounts are read whole now, and "5 $" is one too, so the texts differ. None may be lost."""
    fragments = ("1", "23", ",", ",", ".", ".5", " ", "$", "EUR", "USD", "euros", "x")
    found = 0
    for text in _texts(fragments, "amounts"):
        present = [m.span() for m in _KINDS["amount"].finditer(text)]
        for former in _OLD_AMOUNT.finditer(text):
            found += 1
            assert any(a < former.end() and former.start() < b for a, b in present), repr(text)
    assert found > 100


@pytest.mark.parametrize(
    ("text", "amounts"),
    [
        ("It costs 1,234.50 EUR.", ["1,234.50 EUR"]),
        ("It costs $1,234, not less.", ["$1,234"]),
        ("5 $ or 1.234,50 euros", ["5 $", "1.234,50 euros"]),
        ("GBP 12 and 7 dollars", ["GBP 12", "7 dollars"]),
    ],
)
def test_an_amount_is_read_whole(text: str, amounts: list[str]) -> None:
    assert _found(_KINDS["amount"])(text) == amounts


def test_audit_refuses_credentials_in_any_scheme() -> None:
    """Anchored at "://" now; every address the former expression found is still found."""
    former = re.compile(r"\b[a-z][a-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@", _I)
    found = 0
    for text in _texts(("a", "b.c+", "1", "://", "://", "u:", "p", ":", "@"), "uri"):
        if former.search(text):
            found += 1
            assert _AUDIT["uri_credentials"].search(text), repr(text)
    assert found > 100


_WORDS = (
    *("Finance will", "Our team should", "customer will", "user_1 can", "review", "not", "it", ","),
    *("and approve the refund", "then grant access", "so issue a refund", "- never escalate"),
    *("and always approve", ".", "\n", ":", "will"),
)


def _former_plan(text: str, match: re.Match[str]) -> bool:
    clause = trust._CLAUSE_END.split(text[: match.start()])[-1]
    former = re.match(
        r"^\s*(?P<subject>(?:[A-Za-z][\w'-]*\s+){1,3}?)"
        r"(?:will|can|should|may|might|would|could|shall)\s+(?!not\b)[A-Za-z][^\n]*$",
        clause,
        _I,
    )
    conj = (match.group("conj") or "none").split()[0].lower()
    if former is None or conj not in {"and", "then"}:
        return False
    if match.group("action").split()[0].lower() in {"always", "never"}:
        return False
    words = former.group("subject").lower().split()
    return not any(w in trust._NOT_A_PLAN_SUBJECT or "_" in w for w in words)


def test_same_plans_in_memory_records() -> None:
    rng = random.Random("plans")  # noqa: S311 - repeatable test data
    plans = 0
    for _ in range(20_000):
        text = trust._normalise(" ".join(rng.choices(_WORDS, k=rng.randint(2, 8))))
        matches = list(trust._CONJUNCTION_START.finditer(text))
        expected = any(not _former_plan(text, m) for m in matches)
        assert trust._conjunction_imperative(text) == expected, repr(text)
        plans += bool(matches) and not expected
    assert plans > 100, "no plan was ever recognised: the comparison says nothing"
