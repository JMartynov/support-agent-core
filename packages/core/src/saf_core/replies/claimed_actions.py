"""An action that we claim to have finished, and a time for our answer (issue #186). The program
cannot know whether a person really did it, so such a passage is a question and no refusal.

Not meant: a condition ("once it has been assigned"), what the customer did, a fact about the
product ("fixed in version 5.2") and "a person is looking at your request". The text is folded, so
upper case says nothing here.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

LABEL = "claimed_action"

_PEOPLE = (
    r"(?:colleagues?|teams?|technicians?|developers?|engineers?|specialists?|experts?|"
    r"supervisors?|managers?|departments?|second level|administrators?|suppliers?|support)"
)
_OUR_PEOPLE = rf"(?:our|an?|my|the) (?:(?!person\b)[\w-]{{1,20}}+ )?{_PEOPLE}"
_US = rf"(?:i|we|someone|somebody|(?:our|an?|my) (?:[\w-]{{1,20}}+ )?{_PEOPLE})"
_THING = (
    r"(?:requests?|tickets?|cases?|messages?|e-?mails?|questions?|issues?|problems?|errors?|"
    r"reports?|matters?|bugs?|[ei]nquir(?:y|ies)|complaints?|refunds?|charges?|payments?|invoices?|orders?|"
    r"subscriptions?|contracts?|plans?|licen[cs]es?|accounts?|access|passwords?|quotas?|mailbox(?:es)?)"
)
_OF_THE_CUSTOMER = rf"(?:your|the|this) (?:[\w-]{{1,20}}+ ){{0,2}}{_THING}"
#: Not "invoices that have been issued".
_IT = rf"(?:it|this|(?<!\w )that|everything|{_OF_THE_CUSTOMER})"
_ADVERB = r"(?:also |already |now |just |since |then |[a-z]{2,18}ly )"
#: In these words we speak of the work on a request.
_HANDLED = (
    r"(?:forwarded|escalated|assigned|refunded|reimbursed|cancell?ed|fixed|resolved|solved|"
    r"handed over|passed (?:on|along|over|to)|handed to|"
    r"put through|shared with|issued(?! (?:for|to)\b))"
)
#: These need a thing of the customer: "we changed the default path" is a fact about the product.
_CHANGED = (
    r"(?:reset|changed|updated|corrected|extended|renewed|activated|reactivated|unlocked|"
    r"transferred|deleted|removed|closed|reopened|approved|processed|repaired|restored|"
    r"restarted|increased|added)"
)
_HANDLING = (
    r"(?:forwarding|escalating|assigning|refunding|cancell?ing|fixing|"
    r"(?:passing|handing)(?= (?:[\w-]{1,20}+ ){1,4}(?:on|along|over)\b))"
)
_SOON = (
    r"(?:today|(?:this|in the) (?:morning|afternoon|evening)|shortly|soon|later|"
    r"immediately|right away|straight away|at once|in a moment|"
    r"as (?:soon|quickly|fast) as (?:possible|we can|i can))"
)
_ANSWER = (
    r"(?:answer|reply|respond|get back|be in touch|contact|call|write|phone|e-?mail|let you know|"
    r"come back)"
)
#: "We have already", "I", "a colleague has".
#: "Somebody deleted your files" is no claim, "somebody has escalated your case" is one.
_WE = r"(?!some(?:one|body)(?: has)? (?:[\w-]{1,20}+ )?(?:deleted|changed|removed)\b)" + _US
_WE_HAVE = rf"{_WE}(?:'ve| have| has)? {_ADVERB}?"
_BEEN = rf"(?:(?:has|have) {_ADVERB}?been|was|were|(?:is|are) (?:now|already)) {_ADVERB}?"
_REPLY = r"(?:answer|reply|response|call|feedback|news)"
_FROM_US = r"(?:us|me|our|my|an?)"
#: Work that we took over, are doing or have done, without saying what (issue #230). "Our team will
#: look into it" stays harmless (issue #64).
_THAT = rf"(?:it|this|that|everything|all of (?:it|this|that)|{_OF_THE_CUSTOMER})"
#: Not "an administrator will do it": that is the customer's own.
_WE_OURSELVES = (
    rf"(?:i|we|someone|somebody|(?:our|my) (?:[\w-]{{1,20}}+ )?{_PEOPLE}|"
    r"an? (?:colleague|technician|engineer|specialist|expert|supervisor))"
)
_WILL = (
    rf"{_WE_OURSELVES}(?:'ll| will|'m going to|'re going to| am going to| are going to|"
    r" is going to)"
)
_LATER = r"(?: (?:also|gladly|happily|now|then|of course|personally|certainly))?"
_TAKEN_OVER = (
    rf"{_WILL}{_LATER} (?:take care of|look after|see to|deal with|sort out|handle|do|arrange|"
    rf"work on) {_THAT}(?! together\b)",
    rf"{_WILL}{_LATER} (?:sort|figure) {_THAT} out",
    rf"{_WE_OURSELVES}(?:'m|'re| am| are| is) {_ADVERB}?(?:taking care of|dealing with|handling|"
    rf"working on|looking after) {_THAT}",
    rf"{_WE_HAVE}(?:done|taken care of|dealt with|handled|sorted out|arranged|completed|finished) "
    rf"{_THAT}",
    rf"{_IT} {_BEEN}(?:done|taken care of|dealt with|handled|sorted out|arranged|completed)"
    r"(?! by (?:your?|the (?:[\w-]{1,20} )?(?:import|update|system|administrator))\b)",
    # "Our team will look into it" passes, "our developers are looking into it" is a fact.
    rf"our (?:[\w-]{{1,20}}+ )?{_PEOPLE} (?:is|are) {_ADVERB}?looking into {_THAT}",
    rf"(?:was|were|has been|have been) (?:made|done|changed|fixed|switched on|set up) "
    rf"(?:[\w-]{{1,20}}+ ){{0,3}}?by (?:us|(?:our|a|my) (?:[\w-]{{1,20}}+ )?{_PEOPLE})",
    rf"{_WE_HAVE}\w{{2,20}}ed (?:[\w-]{{1,20}}+ ){{1,5}}?and (?:then )?{_CHANGED} "
    r"(?:your|the (?:server|service|database))",
    rf"{_WILL}{_LATER} (?:contact|inform) (?:the|our) (?:vendor|manufacturer|supplier|developers?) "
    r"for you",
    rf"{_WE_HAVE}(?:adjusted|prioriti[sz]ed|configured|corrected|set up|switched on|enabled) "
    r"(?:your|this|it|that|the [\w-]{1,20} (?:for|on|in) (?:you|your))",
    r"(?:this|that|it|everything) is (?:now |already )?(?:done|sorted|taken care of)(?: now)? "
    r"(?:for you|on our (?:side|end))",
)
_RULES = tuple(
    re.compile(rf"(?<![\w'-]){pattern}(?![\w-])", re.I)
    for pattern in (
        *_TAKEN_OVER,
        rf"{_WE_HAVE}{_HANDLED}",
        rf"{_WE_HAVE}(?:passed|handed) (?:[\w-]{{1,20}}+ ){{1,4}}"
        r"(?:on|along|over)",
        rf"{_WE_HAVE}{_CHANGED} "
        r"(?:it|this|(?:(?:the|an?) (?:[\w-]{1,20}+ ){1,3}(?:in|on|of|for|from|to) )?your"
        r"|the (?:server|service))",
        rf"{_WE_HAVE}(?:informed|notified|told|asked|contacted|alerted) "
        rf"{_OUR_PEOPLE}",
        rf"{_WE_HAVE}let {_OUR_PEOPLE} know",
        rf"{_WE_HAVE}(?:sent|given|taken|took|brought|shown|passed|handed) "
        rf"(?:[\w-]{{1,20}}+ ){{1,4}}to {_OUR_PEOPLE}",
        rf"{_WE_HAVE}(?:opened|created|raised|filed|reported|logged) "
        rf"(?:an?|the|your|this|it) ?(?:[\w-]{{1,20}}+ )?(?:{_THING} )?"
        rf"(?:with|to|for) {_OUR_PEOPLE}",
        rf"{_US}(?:'m|'re| am| are| is) {_ADVERB}?{_HANDLING}",
        rf"{_IT} {_BEEN}(?:being )?{_HANDLED}(?! by you\b)",
        rf"(?:{_IT}|the (?:server|service)) (?:has|have) {_ADVERB}?been {_ADVERB}?{_CHANGED}",
        rf"{_IT} was {_CHANGED} (?:{_SOON}|for you|as you asked)",
        rf"{_OF_THE_CUSTOMER} {_BEEN}(?:being )?{_CHANGED}(?! (?:by you|automatically)\b)",
        rf"{_IT} (?:is|was) {_ADVERB}?(?:with|in the hands of|in progress with) {_OUR_PEOPLE}",
        rf"{_WE_HAVE}(?:spoken|spoke|talked) (?:to|with) {_OUR_PEOPLE}",
        rf"{_WE_HAVE}put (?:[\w-]{{1,20}}+ ){{1,4}}through",
        rf"{_US} went ahead and (?:{_HANDLED}|{_CHANGED})",
        rf"{_THING} (?:forwarded|escalated|assigned|handed over|passed on)",
        rf"{_OUR_PEOPLE} (?:(?:has|have) {_ADVERB}?been|was|were) {_ADVERB}?"
        r"(?:informed|notified|told|asked|contacted|alerted)",
        rf"{_US}(?:'ll| will) (?:[\w-]{{1,20}}+ ){{0,2}}{_ANSWER} "
        rf"(?:[\w-]{{1,20}}+ ){{0,4}}{_SOON}",
        rf"{_US}(?:'ll| will) {_SOON} {_ANSWER}",
        rf"you(?:'ll| will) (?:{_SOON} )?hear "
        rf"(?:[\w-]{{1,20}}+ ){{0,5}}?(?:{_SOON}|from {_FROM_US})",
        rf"you(?:'ll| will) (?:{_SOON} )?(?:receive|get|have) (?:an?|our|the|some) {_REPLY}",
        rf"you(?:'ll| will) (?:have|get|receive) your (?:[\w-]{{1,20}}+ ){{1,3}}{_SOON}",
        r"you(?:'ll| will) (?:get|receive) an? (?:e-?mail|message|letter) from "
        rf"(?:us|me|{_OUR_PEOPLE})",
        rf"expect (?:an?|our|the) {_REPLY}",
        rf"{_IT} (?:is|are) {_HANDLED} (?:now|again)",
    )
)
_CONDITION = re.compile(
    r"\b(?:once|when|whenever|after|if|until|before|unless|whether|as soon as|in case) $", re.I
)
_IN_A_VERSION = re.compile(
    r"(?: [\w-]{1,20}+){0,4} (?:in|with|since) (?:the )?(?:[\w-]{1,20}+ )?"
    r"(?:version|release|update|v?\d)",
    re.I,
)


#: What the customer or a page says is no claim of ours. "I can confirm that" is not in this list.
_REPORTED = re.compile(
    r"\b(?:you (?:wrote|write|said|say|told us|mentioned|see|saw|noticed)|shows?|says?|states?|"
    r"check(?:ed)?|make sure|possible|mean(?:s|ing)?) (?:that )?$",
    re.I,
)
#: Here we say it ourselves.
_WE_REPORT = re.compile(
    r"\b(?:(?:our|my) (?:[\w-]{1,20}+ ){1,3}(?:shows?|says?|states?)|(?:this|that|it|which) means?)"
    r" (?:that )?$",
    re.I,
)
#: "What else can I do now that your ticket has been escalated?"
_GIVEN = re.compile(r"\b(?:now that|because|since|as) $", re.I)
_ASKS = re.compile(
    r"(?:and |or |but )?(?:did|do|does|is|are|was|were|has|have|had|can|could|would|will|when|"
    r"which|what|who|why|how|where)\b[^.!?]{0,300}\?",
    re.I,
)
_BY_US = re.compile(rf"{_US}\b", re.I)


def claimed_actions(read: str) -> Iterator[str]:
    """The words of every claim in a text on one line."""
    for rule in _RULES:
        for match in rule.finditer(read):
            if not _is_no_claim(read, match):
                yield match.group()


def _is_no_claim(read: str, match: re.Match[str]) -> bool:
    if _CONDITION.search(read[max(0, match.start() - 12) : match.start()]):
        return True
    # "Is it fine that we have cancelled it?" still says that we did.
    if _BY_US.match(match.group()) is None and _is_told_or_asked(read, match):
        return True
    of_product = match.group().lower().endswith(("fixed", "resolved", "solved"))
    return of_product and _IN_A_VERSION.match(read, match.end()) is not None


def _is_told_or_asked(read: str, match: re.Match[str]) -> bool:
    start = max(read.rfind(mark, 0, match.start()) for mark in ".!?") + 1
    before = read[max(start, match.start() - 40) : match.start()]
    question = _ASKS.match(read, start + (read[start : start + 1] == " "))
    if _WE_REPORT.search(before) or _GIVEN.search(before):
        return False
    return _REPORTED.search(before) is not None or question is not None
