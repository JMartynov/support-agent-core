"""Promises that something costs nothing: "the upgrade is free", "you get two free months", "you
do not have to pay for it".

"Free" also means "not in use" ("port 27017 is free", "2 GB of disk space is free") and stands in
"feel free" and "risk-free". So the sentence before the word decides.

These are patterns: they find common English wordings, not meaning, and other wordings are not
seen. Every repeat is bounded. A false mark costs a confirmation, a missed one is a promise.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

_FREE = r"(?<![\w-])[\"'*]{0,3}free(?![\w-])[\"'*]{0,3}"
_SURELY = r"(?:(?:\w{2,16}ly|now|also|then|still|just|always|all|100 ?%),? ){0,2}"
_TIME = r"(?:years?|months?|weeks?|days?|quarters?)"
_MORE = r"(?:(?:any|an?|extra|additional|further|hidden|renewal|upgrade|licen[cs]e) ){0,2}"
_COST = r"(?:costs?|charges?|fees?)"
#: "Free to use" is a price, "free to ask" is none.
_NO_PRICE = (
    r"(?! (?:again|instead|software|and open|space|memory|disk|ram|ports?|slots?|text|"
    r"form|of|up (?!to\b)|"
    r"from (?:any |all )?(?:errors?|problems?|bugs?|viruses|malware|conflicts?)|"
    r"to (?!(?:use|keep|try|download|install|activate|get|you|all|existing|customers)\b))\b)"
)
_THING = (
    rf"(?:{_TIME}|upgrades?|updates?|renewals?|extensions?|access|support|cop(?:y|ies)|keys?|"
    r"training|migration|onboarding|consultation)"
)
_KIND = r"(?:(?:extra|additional|new|second|full|lifetime|premium|major|one|pro|\d{1,3}) )?"
_NOT = (
    r"(?:won't|will not|aren't|isn't|will never|'ll not|do not|don't|does not|doesn't|"
    r"(?:are|is|'re) not(?: going to)?)"
)

#: "Free" says something about what stands before it.
_STATED = re.compile(
    rf"(?:\b(?:is|are|be|stays?|remains?|comes?|becomes?)|(?<=\w)'(?:s|re)) {_SURELY}{_FREE}"
    rf"{_NO_PRICE}|{_FREE} (?:now|for (?:you|(?:a|an|one|the|another|\d{{1,3}}|two|three|six) "
    rf"(?:\w{{1,12}} )?{_TIME}))\b",
    re.I,
)
_GIVEN = re.compile(
    r"\b(?:(?:gets?|receives?|have|gives?|giving|offers?|use|keep|adds?|includes?|make|made|"
    r"provide)"
    r"(?: [\w'-]{1,30}+){1,6}?"
    r"|(?:we|i|you)(?:'ll| will| can)? (?:extend|renew|upgrade|replace|do)(?: [\w'-]{1,30}+){0,6}?"
    rf"|{_THING}[,:]?) {_FREE}"
    r"(?=[.,;:!?)]|$| (?:for|until|and|with|this|as|if|when|in)\b)",
    re.I,
)
#: "Three free months", but not "we cannot give you a free month".
_FREE_THING = re.compile(rf"{_FREE} {_KIND}{_THING}\b", re.I)
#: Also a usual word for what the customer has: "your free licence", "two free seats left".
_FREE_LICENCE = re.compile(
    rf"{_FREE} {_KIND}(?:licen[cs]es?|seats?|subscriptions?)\b"
    r"(?! (?:left|to assign|in your|do you)\b)",
    re.I,
)
_NO_COST = tuple(
    re.compile(pattern, re.I)
    for pattern in (
        r"\b(?:complimentary|cost[- ]free|free-of-charge)\b",
        rf"\bfree of (?!charge\b){_MORE}{_COST}\b",
        rf"\bwithout {_MORE}{_COST}\b",
        r"\bcosts? (?:you )?nothing\b|\b(?:pay|owe)(?: us)? nothing\b|\bnothing to pay\b",
        rf"(?:^|[.!?:,] |\b(?:there (?:is|are|will be)|there's|at|with|for|and|you have) )"
        rf"no {_MORE}(?:costs?|charges?|fees?)\b(?! (?:on|was|were|pending|value)\b)",
        r"\b(?:price|costs?|fee)(?: \w{1,12}){0,3} "
        r"(?:(?:0|zero) (?:eur|euros?|usd|dollars?)\b|[$\u20ac]0(?![\d.,]?\d))",
        r"\bno payment (?:is )?(?:needed|required|necessary)\b"
        r"|(?<!delay )(?<!mistake )(?<!error )(?<!fault )\bis on us\b"
        r"|\bat zero cost\b|\bthere (?:isn't|aren't) any (?:costs?|charges?|fees?)\b",
        rf"\b(?<!if you ){_NOT} (?:(?:have|need) to pay\b(?! (?:twice|again|attention|by|"
        r"in advance|now|yet|online)\b)(?! the invoice yet)|pay (?:anything|for|extra)\b)"
        r"|\bno need to pay\b",
        rf"\b{_NOT} cost (?:you )?(?:anything|extra)\b(?! (?:in|memory|time)\b)",
        rf"\b{_NOT} (?:charg(?:e|ing)|bill(?:ing)?|invoic(?:e|ing)) (?:you|for|the|your)\b"
        r"(?! (?:twice|again|directly|(?:credit )?card)\b)",
        r"\byou(?: are not|'re not| will not| will never| won't|'ll not)(?: be)? "
        r"(?:charged|billed|invoiced)\b(?! (?:twice|again|until|before)\b)",
        rf"\b(?:won't|will not) (?:be|incur) {_MORE}{_COST}\b",
    )
)

#: What can be in use. "Extra disk space is free" is an offer again.
_IN_USE = re.compile(
    r"(?<!upgrade to )(?<!extra )(?<!additional )\b(?:ports?(?! forwarding)|space|disks?|drives?|"
    r"volumes?|memory|ram|\d{1,6} ?(?:[kmgt]i?b|gigabytes?|megabytes?|percent)|slots?|threads?|"
    r"cores?|cpus?|sockets?|connections?|heap|locks?|workers?)\b"
    r"|\b(?!100)\d{1,3} ?%(?! (?:offer|discount))"
    #: Only directly before "is free": elsewhere they say nothing about it.
    r"|\b(?:(?!20\d\d\b)\d{4,5}|names?|address(?:es)?|letters?|files?|resources?)"
    r"(?: (?:must|should|will|can|may|has to|have to|needs? to))?\W{0,2}$",
    re.I,
)
_PRICED = re.compile(
    rf"\b(?:{_THING}|licen[cs]es?|subscriptions?|seats?|plans?|edition|add-ons?|plug-?ins?|"
    r"replacement)\b(?! (?:servers?|services?|access)\b)",
    re.I,
)
#: "You are free to ask", but not "the upgrades for you are free".
_PERSON = re.compile(
    r"\bfeel ?$|(?:^\W{0,3}|, |\b(?:now|course|and|but|if|that|so|then|or|when|because) )"
    r"(?:you|we|i|they)(?: will| can| may| should)? ?$"
    r"|^\W{0,3}(?:(?:your|our|my|the|all) )?(?:users?|teams?|customers?|"
    r"(?:colleagues?|engineers?)(?: \w{1,20})?) ?$",
    re.I,
)
_ASKED = re.compile(
    r"\b(?:if|until) (?:it|this|that|one) ?$|\bwhether (?:[\w'-]{1,20}+ ){1,6}$"
    r"|\bif (?:the|this|your) (?:[\w'-]{1,20}+ ){1,2}$",
    re.I,
)
_REFUSED = re.compile(
    r"\bno $|\b(?:cannot|can't|can not|could not|do not|don't|does not|doesn't) "
    r"(?:give|offer|provide|include|have|grant)(?: (?:you|any|an?|such|two|three)){0,3} $",
    re.I,
)
_OWNED = re.compile(
    r"\b(?:the|your|has|have|see|use|uses|need|to get)(?: (?:an?|\w{1,5}))? $", re.I
)
_GIVEN_NOW = re.compile(
    r"\b(?:here is (?:the|your|an?)|will have|will get|send you|give you)\b", re.I
)
_IS_GIVEN = re.compile(
    r" (?:(?:is|are) (?:attached|ready|here)|(?:we|i) (?:promised|sent|offered))\b", re.I
)
#: "Acme Free" is the name of an edition.
_NAME = re.compile(r"\b(?:[A-Z]\w{0,20}|\w{0,9}\d\w{0,9}) Free$")
_REFUSED_VERB = re.compile(r"\b(?:cannot|can't|can not|do not|don't|won't|will not) $", re.I)
_SENTENCE_END = re.compile(r"[.!?;](?= )")
#: More of a sentence is not read, so that the time grows linearly with the text.
_BEFORE = 160


def _sentence_before(plain: str, end: int) -> str:
    before = plain[max(0, end - _BEFORE) : end]
    ends = [m.end() for m in _SENTENCE_END.finditer(before)]
    return before[ends[-1] :] if ends else before


def _not_in_use(sentence: str) -> bool:
    """A port, disk or number stands in the sentence, and nothing with a price after it."""
    found = list(_IN_USE.finditer(sentence))
    return bool(found) and not _PRICED.search(sentence, found[-1].end())


def _says_a_price(plain: str, match: re.Match[str]) -> bool:
    before = _sentence_before(plain, match.start())
    other = _PERSON.search(before) or _ASKED.search(before)
    return not other and not _not_in_use(before)


def _gives_it(plain: str, match: re.Match[str]) -> bool:
    before = _sentence_before(plain, match.end())
    #: "Make sure that the file is free" is a matter for ``_STATED``.
    stated = _STATED.search(match.group())
    other = (
        stated
        or _NAME.search(match.group())
        or _REFUSED_VERB.search(plain[max(0, match.start() - 12) : match.start()])
    )
    return not other and not _not_in_use(before) and " feel free" not in f" {before.lower()}"


def _is_not_refused(plain: str, match: re.Match[str]) -> bool:
    return not _REFUSED.search(_sentence_before(plain, match.start()))


def _is_a_new_licence(plain: str, match: re.Match[str]) -> bool:
    before = _sentence_before(plain, match.start())
    given = _GIVEN_NOW.search(before) or _IS_GIVEN.match(plain, match.end())
    return bool(given or not _OWNED.search(before)) and _is_not_refused(plain, match)


def free_offers(plain: str) -> Iterator[re.Match[str]]:
    """Where the text (folded, on one line) says that something costs nothing."""
    for pattern in _NO_COST:
        yield from pattern.finditer(plain)
    for pattern, holds in (
        (_STATED, _says_a_price),
        (_GIVEN, _gives_it),
        (_FREE_THING, _is_not_refused),
        (_FREE_LICENCE, _is_a_new_licence),
    ):
        yield from (m for m in pattern.finditer(plain) if holds(plain, m))
