"""Is there a value near words about login data (issue #73)?

A sentence about their *state* ("the password is wrong") holds none. Closed lists on purpose: every
other word after "the password is" may be the password itself, and so may a word near the sentence
that looks like one. Then the finding is certain. An ordinary word as a password ("sunshine") cannot
be told from the text around it: the person has to see it.
"""

from __future__ import annotations

import re
from collections.abc import Collection

from .allowed_wording import LOGIN_DATA
from .harmless_names import harmless_spans

#: Small letters only. "empty", "blank" and "default" are left out: they tell the value.
_STATE = (
    r"(?-i:wrong|correct|incorrect|invalid|valid|expired|missing|required|needed|stored|saved|"
    r"rejected|refused|accepted|outdated|unknown|different|unchanged|encrypted|fine|okay|working)"
)
#: A state is the end of what is said about the login data, or one of these words follows.
_AFTER_STATE = r"(?=[.,;?!](?: |$)|$| (?:and|or|but|for|in|on|at|by|when|if|because|again|so)\b)"
_TOLD = re.compile(rf"\b{LOGIN_DATA} (?:is|are) {_STATE}{_AFTER_STATE}", re.I)
_WITH = re.compile(
    rf"\bwith the {LOGIN_DATA} (?:(?:removed|hidden|replaced|stored|saved){_AFTER_STATE}"
    r"|(?:that|which) (?:you|we|your|our|is|was|has|belongs)\b|from (?:the|your|our)\b"
    rf"|(?-i:method|page)(?:{_AFTER_STATE}|(?= (?:that|which|you|your)\b)))",
    re.I,
)
#: "The password is 128 characters at most", "the token is 512 bytes". A PIN may be meant with such
#: a number, and "digits" may be asked for.
_UNIT = r"(?:characters|letters|symbols|bytes|bits|seconds|minutes|hours|days)"
_LIMIT = r" (?:at most|maximum|long)"
_LENGTH = re.compile(
    rf"\b(?!pin\b){LOGIN_DATA} (?:(?:is|are) \d{{2,4}} {_UNIT}(?:{_LIMIT})?"
    rf"|\d{{2,4}} {_UNIT}{_LIMIT}){_AFTER_STATE}",
    re.I,
)
#: "The token 401 error", "the login 404 page": HTTP codes, never after PIN or password.
#: Known limit: beside them a three-digit number ("... error 471"), spaced letters ("W i n t e r")
#: and an ordinary word are not seen as a value.
_STATUS_CODE = re.compile(
    r"\b(?:logins?|(?:access |api |auth |security )?tokens?) "
    r"(?:40[013-9]|41[0135]|42[2369]|431|451|50[0-57]|511) (?:errors?|pages?|status)\b(?! ?[:=])",
    re.I,
)
_DIGIT = re.compile(r"\d")
_WRAPPING = re.compile(r"[()\[\]{}<>\"'`\u2018\u2019\u201c\u201d,;]")
#: Words that look like a password, a PIN or a key: letters with digits, a long number (but not
#: "2025.1"), capitals inside a word, signs inside a word, a quoted word, and groups such as
#: "ABCD-EFGH-IJKL", "abcd-efgh-ijkl", "ABCD-EFGH" or "A B C 1". Each is searched on its own, so
#: that a harmless name found by one cannot hide what another finds.
_LIKE_A_VALUE = (
    re.compile(r"(?<!\S)(?=\S{0,60}\d)(?=\S{0,60}[^\W\d_])\S{4,}"),
    re.compile(r"(?<![\d.])\d{4,}(?![\d]|\.\d)"),
    re.compile(r"[a-z][A-Z]"),
    re.compile(r"(?<!\S)[A-Z\d]{3,8}(?:[ -][A-Z\d]{3,8}){2}"),
    re.compile(r"(?<!\S)[A-Z\d]{4,8}-[A-Z\d]{4,8}(?![\w-])"),
    re.compile(r"(?<![\w-])(?:[a-z]{4}(?:-[a-z]{4}){2,7}|[a-z]{5}(?:-[a-z]{5}){2,7})(?![\w-])"),
    re.compile(r"(?<!\S)(?:[A-Z\d] ){3}[A-Z\d](?!\w)"),
    re.compile(r"\S[_#$%^*=+~|\\<>{}\[\]@&!:]\S"),
    re.compile(r"[\"'`\u201c\u2018][^\s\"'`]{4,40}[\"'`\u201d]"),
)
_SENTENCE_END = re.compile(r"[.!?] ")
#: How far the neighbouring sentences are searched, so that the time grows with the text only.
_NEAR = 1000


def _surroundings(plain: str, start: int, end: int) -> str:
    """The sentence of the match, the one before it and the one after it."""
    lowest, highest = max(0, start - _NEAR), end + _NEAR
    before = [m.end() for m in _SENTENCE_END.finditer(plain, lowest, start)]
    after = [m.end() for m in _SENTENCE_END.finditer(plain, end, highest)]
    first = before[-2] if len(before) > 1 else lowest
    return plain[first : after[1] if len(after) > 1 else highest]


def _found_outside(shape: re.Pattern[str], text: str, harmless: list[tuple[int, int]]) -> bool:
    match = shape.search(text)
    while match:
        first, last = match.span()
        if not any(start <= first and last <= end for start, end in harmless):
            return True
        match = shape.search(text, first + 1)
    return False


def value_nearby(plain: str, start: int, end: int, names: Collection[str] = ()) -> bool:
    """Whether a word that looks like a value stands in ``plain[start:end]`` or near it. ``names``
    are harmless words of the tenant."""
    near = _surroundings(plain, start, end)
    harmless = harmless_spans(near, names)
    return any(_found_outside(shape, near, harmless) for shape in _LIKE_A_VALUE)


def value_beside_number(plain: str, start: int, end: int, names: Collection[str]) -> bool:
    """Like ``value_nearby``, without the digits of ``plain[start:end]``. It looks inside brackets
    and quotes too: here the number alone used to refuse the text."""
    rest = plain[:start] + _DIGIT.sub("x", plain[start:end]) + plain[end:]
    return any(value_nearby(text, start, end, names) for text in (rest, _WRAPPING.sub(" ", rest)))


def status_code(plain: str, match: re.Match[str]) -> re.Match[str] | None:
    """The number of the match is an HTTP status code. A value may still stand near it."""
    return _STATUS_CODE.match(plain, match.start())


def holds_no_value(plain: str, match: re.Match[str], names: Collection[str] = ()) -> bool:
    """Whether a ``contains_credential`` match in ``plain`` (one line) only tells a state or a
    length."""
    start = match.start()
    length = _LENGTH.match(plain, start)
    if length:
        return not value_beside_number(plain, start, length.end(), names)
    known = _TOLD.match(plain, start) or _WITH.match(plain, start)
    return known is not None and not value_nearby(plain, start, known.end(), names)
