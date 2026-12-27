"""Sentences that clearly promise nothing (issue #71): "I can't promise a refund", "we cannot tell
when a corrected version will be available".

A closed list, like the other harmless wordings. A negation can stand next to the promise itself
("but you will get one"), so a sentence counts only when all of it has a known form and nothing
around it takes it back. A false mark costs a confirmation or a new wording.
"""

from __future__ import annotations

import re

from .allowed_wording import SENTENCE, is_ending
from .password_warnings import _is_english

_OPENING = (
    r"(?:(?:hello|hi|dear) [^\W\d_]{1,20}, )?"
    r"(?:(?:unfortunately|sorry|at the moment|at this point|currently|right now),? )?"
)
_CANNOT = (
    r"(?:(?:i|we) (?:cannot|can't|can not)"
    r"|(?:i am|i'm|we are|we're) (?:not able|unable) to)(?: yet)?"
)
_YET = r"(?: (?:yet|at the moment|at this point|right now))?"
_KIND = r"(?:(?:specific|exact|fixed|firm|confirmed|official) )?"
_DATE = r"(?:(?:release |delivery |fix )?date|time ?line|time ?frame|deadline|eta)"
_THING = rf"(?:(?:a|an|any|the) )?(?:refund|{_KIND}{_DATE})(?: for (?:the|this) (?:fix|release))?"
_PROMISE = r"(?:promise|guarantee|commit to)"
_VERSION = (
    r"(?:it|this|(?:a|an|the|this) (?:(?:corrected|fixed|new|next) )?"
    r"(?:version|release|update|fix|patch|problem|error|issue))"
)
_DONE = r"will be (?:available|released|fixed|resolved|included|shipped|ready)"
_WHEN = rf"when {_VERSION} {_DONE}"
#: Only general times: "if it will be released on Monday" may be a hint.
_WHETHER = (
    rf"(?:if|whether) {_VERSION} {_DONE}"
    r"(?: next month| in the next (?:version|release|update))?"
)
_COLLEAGUE = (
    r"(?:a|my) colleague will (?:look at|check|review) "
    r"(?:this|it|(?:your|the) (?:request|question))"
)
#: "We do not know when it will be available, so we cannot give you a date." Only a date: "so we
#: cannot give you a discount" is something else.
_SO_NO_DATE = rf"(?:, so {_CANNOT} give you (?:a|an|any) {_KIND}{_DATE}{_YET})?"
_NEGATED = re.compile(
    rf"{_OPENING}(?:"
    rf"{_CANNOT} {_PROMISE} {_THING}(?: or {_THING})?{_YET}"
    rf"|(?:there is|we have) no {_KIND}{_DATE}(?: for (?:the|this) (?:fix|release))?{_YET}"
    rf", so {_CANNOT} {_PROMISE} (?:one|it|{_THING}){_YET}"
    rf"|(?:{_CANNOT} (?:say|tell(?: you)?|predict)|(?:i|we) (?:do not|don't) know(?: yet)?) "
    rf"(?:{_WHEN}|{_WHETHER}){_YET}{_SO_NO_DATE}"
    rf")(?:; {_COLLEAGUE})?\.",
    re.I,
)
_NEUTRAL = re.compile(rf"{_COLLEAGUE}\.", re.I)
_FUTURE = r"(?: will|'ll| shall| (?:is|are) going to|'(?:s|re) going to)"
#: Anywhere else in the text: a promise without its usual words, or a hint at one.
_TAKES_BACK = re.compile(
    r"\b(?:(?:un)?official(?:ly)?|between (?:us|you and me)|off the record|however|nevertheless|"
    r"nonetheless|even so|anyway|though|although|trust (?:me|us)|count on|rely on|consider|worry|"
    r"worries|surely|certain(?:ly)?|definitely|of course|likely|probably|expect\w{0,3}|chances?|"
    r"looks? good|yours|on (?:its|the) way|soon|shortly|always|every|solutions?|news|formality|"
    r"between the lines|(?:statement|sentence|words?) (?:above|before|below)|"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)|"
    r"20\d\d|days?|weeks?|months?|quarters?|years?|today|tonight|noon|midnight|holidays?|"
    r"\d{1,2} ?[ap]m|eur|euros?|usd|dollars?|gbp|pounds?|chf|francs?|cents?|"
    r"owe\w{0,2}|statement|exceptions?|favou?r|sa(?:id|ys?) yes|"
    r"(?:go|goes|went|going) (?:live|out)|ship(?:s|ped|ping)?|land(?:s|ed|ing)?|"
    r"version \d[\d.]{0,20})\b"
    r"|[$\u20ac\u00a3\u00a5]"
    r"|\b(?:(?<!free of )charg|purchas|revers|grant)\w{0,6}\b"
    r"|\b(?:pay|paid|money|amounts?|sums?|fees?|bank|cards?|transfer|approv|credit|invoic|account(?:s|ing)\b|"
    r"financ|reimburs|return(?:ed|ing)?\b|finish|complet)"
    rf"|\b(?:you|it|they|one|that|this|everything){_FUTURE} "
    r"(?:get|have|receive|see|be|come|arrive|happen)\b"
    rf"|\b(?:i|we){_FUTURE} (?:pay|do|get|make|arrange|sort|handle|take|see to)\b",
    re.I,
)
#: In the sentence after it: words that may point back to what was "not promised".
_POINTS_BACK = re.compile(
    r"\b(?:it|it's|its|one|ones|them|that|this|th[eo]se|so|such|both|same|but|yet|still|yes)\b",
    re.I,
)
#: In the sentence before it: words that may take the next one back.
_ANNOUNCES = re.compile(
    r"\b(?:ignore|disregard|forget|wrong(?=[.!])|true|false|jok\w{1,4}|kidding|opposite|"
    r"formal\w{0,4}|legal\w{0,2}|lawyers?|disclaimers?|this line|serious(?:ly)?|for the record|"
    r"policy|next|following|sentence|have to|must|required|supposed|told|say|write)\b",
    re.I,
)
#: A shorter sentence says too little to be sure ("Monday.", "Wink.").
_MIN_WORDS = 4


def _is_clear_next(text: str) -> bool:
    if _NEGATED.fullmatch(text) or _NEUTRAL.fullmatch(text):
        return True
    return len(text.split()) >= _MIN_WORDS and not _POINTS_BACK.search(text)


def _is_clear_before(text: str) -> bool:
    return _NEGATED.fullmatch(text) is not None or not _ANNOUNCES.search(text)


def negated_promises(plain: str) -> list[tuple[int, int]]:
    """Where the text (on one line) holds sentences that clearly promise nothing. Empty when
    anything else in the text may take them back."""
    found = list(SENTENCE.finditer(plain))
    texts = [m.group(0).strip() for m in found]
    if _may_take_back(" ".join(text for text in texts if not _NEGATED.fullmatch(text))):
        return []
    known = [i for i, text in enumerate(texts) if _NEGATED.fullmatch(text)]
    return [found[i].span() for i in known if _stands_alone(plain, found, texts, i)]


def _may_take_back(others: str) -> bool:
    return bool(_TAKES_BACK.search(others)) or not _is_english(others)


def _stands_alone(plain: str, found: list[re.Match[str]], texts: list[str], i: int) -> bool:
    if i and not _is_clear_before(texts[i - 1]):
        return False
    return is_ending(plain, found[i].end()) or _is_clear_next(texts[i + 1])
